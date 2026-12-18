"""League board, rival dossier, tracking and the custom simulator."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Query, Request, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from overtake.core.config import settings
from overtake.core.errors import (
    Forbidden,
    NotFound,
    NotSimulatedYet,
    PaymentRequired,
    ValidationError,
)
from overtake.core.logging import get_logger
from overtake.engine.projections import recent_accuracy, team_short_names
from overtake.engine.simulator import Scenario, SimulationResult, Simulator
from overtake.models import (
    League,
    Manager,
    RawSnapshot,
    RivalProfile,
    Simulation,
    User,
    UserLeague,
)
from overtake.routes.deps import (
    CurrentUser,
    DbSession,
    OptionalUser,
    ProContext,
    RequirePro,
    consume_rate_limit,
    rate_limit,
    require_tracked_league,
    validate_entry_id,
    validate_league_id,
)
from overtake.routes.schemas import (
    DataFreshness,
    DossierOut,
    FreeRivalOut,
    LeagueBoardOut,
    LeagueBoardRow,
    ProvenanceOut,
    ScenarioMove,
    SimulateOut,
    SimulateRequest,
    SquadOut,
    SquadPlayerOut,
    TrackLeagueOut,
)
from overtake.services import dossier_service as dossiers
from overtake.services import first_view
from overtake.services.entitlements import (
    METRIC_SCENARIO,
    Entitlements,
    gameweek_period,
)
from overtake.services.league_service import (
    build_simulation_input,
    get_next_gameweek,
    latest_simulation,
    load_snapshot,
    player_lookup,
    read_simulation,
    run_and_cache_simulation,
)

log = get_logger(__name__)
router = APIRouter(prefix="/leagues", tags=["leagues"])

STALE_AFTER = timedelta(hours=6)
INGEST_STALE_AFTER = timedelta(hours=3)
# How old a league's own data may be before looking at it queues a refresh.
RESYNC_LEAGUE_AFTER = timedelta(hours=3)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def _provenance(
    db: AsyncSession, result: SimulationResult, row: Simulation | None
) -> ProvenanceOut:
    accuracy = await recent_accuracy(db)
    return ProvenanceOut(
        n_sims=result.n_sims,
        seed=result.seed,
        model_version=result.model_version,
        projection_mae=accuracy.get("mae"),
        projection_gameweeks=accuracy.get("gameweeks", 0),
        computed_at=_as_utc(row.computed_at) if row is not None else None,
        # The input hash identifies the run: same id, same inputs, same odds.
        run_id=result.input_hash[:10] if result.input_hash else None,
        history_complete=result.history_complete,
    )


def odds_match_standings(result: SimulationResult, members: list) -> bool:
    """Whether these odds were simulated from the table about to be shown.

    A league re-read commits new standings before the worker re-simulates, so
    for a while the board would print this week's points beside last week's
    odds. A run stored before it recorded its totals cannot be checked, and is
    not accused of being stale on no evidence.
    """
    if not result.current_totals:
        return True
    current = {m.entry_id: int(m.total or 0) for m in members}
    return current == result.current_totals


def viewer_entry(user: User | None, requested: int | None, members: set[int]) -> int | None:
    """Which manager in this league the person looking at it is.

    The signed-in account decides when its own manager is in the league. The
    `entry` in the URL is only a viewpoint for someone the account cannot
    vouch for — a signed-out visitor who picked their name, or an account
    whose manager is not in this league. Letting the URL win made a link
    shared by Rob show every recipient, signed in or not, as Rob.
    """
    if user is not None and user.fpl_entry_id in members:
        return user.fpl_entry_id
    if requested is not None and requested in members:
        return requested
    return None


async def _queue_recompute(db: AsyncSession, league_id: int) -> None:
    from overtake.workers.jobs import enqueue

    await enqueue(
        db,
        "recompute_league",
        {"league_id": league_id},
        dedupe_key=f"recompute:{league_id}",
    )


async def _resync_if_stale(db: AsyncSession, league: League) -> None:
    """Looking at a league is enough to keep it current.

    Only leagues someone had tracked were ever refreshed, so a league pasted by
    a visitor froze at the moment they pasted it: a tester who came back a week
    later was shown week-old standings under a warning blaming FPL. The dedupe
    key means a page opened by eight people in one league queues one job.
    """
    synced = _as_utc(league.last_synced_at)
    if synced is not None and datetime.now(UTC) - synced <= RESYNC_LEAGUE_AFTER:
        return

    from overtake.workers.jobs import enqueue

    await enqueue(
        db,
        "ingest_league",
        {"league_id": league.id},
        dedupe_key=f"ingest:{league.id}",
    )


async def _freshness(
    db: AsyncSession, league: League, row: Simulation | None, *, odds_current: bool = True
) -> DataFreshness:
    """Never silently stale: the banner is driven by real ingest freshness.

    `fpl_api_ok` reflects when we last successfully read *anything* from the FPL
    API, not when this particular league was synced — a league added by hand or
    seeded locally is not evidence that upstream is down.
    """
    synced = _as_utc(league.last_synced_at)
    computed = _as_utc(row.computed_at) if row is not None else None
    last_ingest = _as_utc(
        (
            await db.execute(
                select(RawSnapshot.fetched_at).order_by(RawSnapshot.fetched_at.desc()).limit(1)
            )
        )
        .scalars()
        .first()
    )
    now = datetime.now(UTC)
    reference = computed or synced
    stale = reference is None or (now - reference) > STALE_AFTER
    api_ok = last_ingest is not None and (now - last_ingest) <= INGEST_STALE_AFTER
    return DataFreshness(
        league_synced_at=synced,
        simulation_computed_at=computed,
        is_stale=stale,
        fpl_api_ok=api_ok,
        odds_match_standings=odds_current,
    )


async def _simulation_for(
    db: AsyncSession, league_id: int
) -> tuple[SimulationResult, Simulation | None]:
    """Read the cache; fall back to the previous gameweek's run, clearly labelled.

    The web app never blocks a user request on a fresh simulation — that work
    belongs to the worker.
    """
    try:
        return await read_simulation(db, league_id)
    except NotSimulatedYet:
        previous = await latest_simulation(db, league_id)
        if previous is None:
            raise
        from overtake.services.league_service import _result_from_row

        return _result_from_row(previous), previous


# ---------------- the demo board ----------------

# Stand-ins for the demo board. League pages are noindex precisely because they
# carry other people's names, so the one board we put on a public page cannot
# carry them either: the squads, the points and the simulation are real, the
# identities are not.
DEMO_NAMES = (
    "Alex",
    "Priya",
    "Dan",
    "Sam",
    "Chloe",
    "Marcus",
    "Ines",
    "Tom",
    "Yusuf",
    "Erin",
    "Kofi",
    "Lena",
    "Rob",
    "Aisha",
    "Niall",
    "Mei",
    "Gus",
    "Farah",
    "Owen",
    "Nadia",
)
DEMO_LEAGUE_NAME = "A real mini-league"


def demo_alias(index: int) -> tuple[int, str, str]:
    """A stable stand-in identity for the nth row: id, manager, team."""
    name = DEMO_NAMES[index % len(DEMO_NAMES)]
    round_number = index // len(DEMO_NAMES)
    label = name if round_number == 0 else f"{name} {round_number + 1}"
    return index + 1, label, f"{label}'s XI"


def anonymise_board(board: LeagueBoardOut) -> LeagueBoardOut:
    """Strip every identity out of a board, keeping all of the arithmetic.

    Three fields identify a person — the FPL entry id, the manager's name and
    their team name — and the entry id appears twice, on the row and again on
    that row's head-to-head odds. Everything else is points and probabilities.
    """
    aliases = {row.manager.entry_id: demo_alias(i) for i, row in enumerate(board.rows)}
    rows = []
    for row in board.rows:
        alias_id, player_name, team_name = aliases[row.manager.entry_id]
        odds = row.odds_vs_you
        rows.append(
            row.model_copy(
                update={
                    "manager": row.manager.model_copy(
                        update={
                            "entry_id": alias_id,
                            "player_name": player_name,
                            "team_name": team_name,
                        }
                    ),
                    "odds_vs_you": (
                        None
                        if odds is None
                        else odds.model_copy(update={"entry_id": aliases[odds.entry_id][0]})
                    ),
                }
            )
        )
    return board.model_copy(
        update={
            "league": {**board.league, "id": 0, "name": DEMO_LEAGUE_NAME},
            "rows": rows,
            "you": aliases[board.you][0] if board.you in aliases else None,
        }
    )


@router.get("/demo", response_model=LeagueBoardOut, dependencies=[rate_limit("league_read")])
async def demo_board(request: Request, db: DbSession) -> LeagueBoardOut:
    """The board a visitor can see without a league ID of their own.

    Of the people who arrived from a search, 2% ever typed a league ID: the
    homepage asked for something they did not have to hand before it would
    show anything. This is the same endpoint's own output over a real league,
    anonymised, with the viewer fixed to a mid-table manager so there is
    somebody above them worth catching.
    """
    league_id = settings.demo_league_id
    if not league_id:
        raise NotFound("There is no demo league to show.")
    # Raises NotFound by itself if the league or its members are not read yet.
    snapshot = await load_snapshot(db, league_id)
    # Mid-table — members come back ranked. At the top there is nothing to
    # chase and at the bottom nothing is catchable; neither teaches a
    # first-time visitor what the column is for.
    viewer = snapshot.members[len(snapshot.members) // 2].entry_id
    board = await league_board(league_id, request, db, None, entry=viewer)
    return anonymise_board(board)


@router.get(
    "/{league_id}",
    response_model=LeagueBoardOut,
    dependencies=[rate_limit("league_read")],
)
async def league_board(
    league_id: int,
    request: Request,
    db: DbSession,
    user: OptionalUser,
    entry: int | None = Query(default=None, description="Your FPL manager ID"),
) -> LeagueBoardOut:
    """The free hook: a ranked board with the probability column.

    Public and unauthenticated on purpose. The share loop only closes if a
    stranger who receives a link can see a real answer without signing up —
    including for a league nobody has visited before; see services/first_view.
    """
    validate_league_id(league_id)
    if await db.get(League, league_id) is None:
        await consume_rate_limit(request, user, "league_first_view")
        await first_view.read_standings(db, league_id)
        # Committed now: the request answers 425 below, and the session
        # dependency rolls back whatever an exception leaves uncommitted.
        await db.commit()

    snapshot = await load_snapshot(db, league_id)
    if snapshot.league.is_public_global:
        raise ValidationError(
            "That is the global league, not a mini-league. Overtake is built for "
            "leagues of people you actually know."
        )

    if not first_view.squads_are_read(snapshot.league):
        # Also the recovery path: a squad read that failed committed nothing,
        # so the next visit lands here and starts another.
        first_view.start_squad_read(league_id)
        raise NotSimulatedYet(first_view.waiting_message(snapshot.league.name))

    await _resync_if_stale(db, snapshot.league)
    result, row = await _simulation_for(db, league_id)
    odds_current = odds_match_standings(result, snapshot.members)
    if not odds_current:
        # The table moved since this run; the worker brings the odds level.
        await _queue_recompute(db, league_id)

    if entry is not None:
        validate_entry_id(entry)
    you = viewer_entry(user, entry, {m.entry_id for m in snapshot.members})

    your_odds = result.odds.get(you, {}) if you is not None else {}
    next_gw = await get_next_gameweek(db)
    standing = dossiers.standing_summary(result, snapshot.members, you)

    rows = [
        LeagueBoardRow(
            manager=dossiers.manager_out(snapshot.managers.get(m.entry_id), m),
            is_you=(m.entry_id == you),
            p_win=result.p_win.get(m.entry_id, 0.0),
            expected_total=result.expected_total.get(m.entry_id, float(m.total or 0)),
            odds_vs_you=(
                dossiers.odds_out(your_odds[m.entry_id]) if m.entry_id in your_odds else None
            ),
        )
        for m in snapshot.members
    ]

    return LeagueBoardOut(
        league={
            "id": snapshot.league.id,
            "name": snapshot.league.name,
            "size": snapshot.league.size,
            "type": snapshot.league.league_type,
        },
        gameweek=result.gameweek,
        deadline_utc=_as_utc(next_gw.deadline_utc) if next_gw else None,
        deadline_gameweek=next_gw.id if next_gw else None,
        rows=rows,
        you=you,
        catchable_count=standing.catchable if standing else None,
        rivals_above=standing.above if standing else None,
        rivals_above_without_odds=standing.without_odds if standing else None,
        total_rivals=max(0, len(snapshot.members) - 1),
        freshness=await _freshness(db, snapshot.league, row, odds_current=odds_current),
        provenance=await _provenance(db, result, row),
    )


@router.get(
    "/{league_id}/rivals/{entry_id}/dossier",
    response_model=DossierOut,
    dependencies=[rate_limit("dossier")],
)
async def rival_dossier(
    league_id: int,
    entry_id: int,
    db: DbSession,
    user: OptionalUser,
    you: int | None = Query(default=None, description="Your FPL manager ID"),
) -> DossierOut:
    """The aha moment.

    The headline odds are free for everyone — the public league board shows
    them anyway. The dossier behind them (what it takes, where the gap is, the
    rival's pattern and the move) is Pro, except for the one rival a free
    account chooses for the season. See `_dossier_access`.
    """
    validate_league_id(league_id)
    validate_entry_id(entry_id)

    snapshot = await load_snapshot(db, league_id)
    rival_member = await dossiers.require_member(snapshot, entry_id)
    if await dossiers.suppressed(db, entry_id):
        raise NotFound("That manager has asked us not to show their data.")

    if you is not None:
        validate_entry_id(you)
    members = {m.entry_id for m in snapshot.members}
    # Same rule as the board; when neither identity is in the league, fall
    # through with what was asked for, so the member check below says so.
    your_entry = viewer_entry(user, you, members) or (
        you if you is not None else (user.fpl_entry_id if user else None)
    )
    if your_entry is None:
        raise ValidationError(
            "Tell us which manager you are so we can work out the gap.",
            code="ENTRY_ID_REQUIRED",
        )
    validate_entry_id(your_entry)
    if your_entry == entry_id:
        raise ValidationError("That is you. Pick a rival to compare against.")
    your_member = await dossiers.require_member(snapshot, your_entry)

    result, row = await _simulation_for(db, league_id)
    odds = result.odds.get(your_entry, {}).get(entry_id)
    if odds is None:
        raise NotSimulatedYet()

    you_out = dossiers.manager_out(snapshot.managers.get(your_entry), your_member)
    rival_out = dossiers.manager_out(snapshot.managers.get(entry_id), rival_member)
    access, reason = await _dossier_access(db, user, league_id, entry_id, rival_out.player_name)
    next_gw = await get_next_gameweek(db)
    deadline = _as_utc(next_gw.deadline_utc) if next_gw else None
    provenance = await _provenance(db, result, row)

    if access != "full":
        # Only what the public league board already shows. The analysis is not
        # blurred or hidden in the page — it is never sent.
        return DossierOut(
            league={"id": snapshot.league.id, "name": snapshot.league.name},
            you=you_out,
            rival=rival_out,
            gameweek=result.gameweek,
            deadline_utc=deadline,
            deadline_gameweek=next_gw.id if next_gw else None,
            odds=dossiers.odds_out(odds),
            gameweeks_left=len(result.remaining_gameweeks),
            their_differentials=[],
            your_differentials=[],
            net_differential_swing=0.0,
            profile=dossiers.profile_out(None),
            move=None,
            narrative=None,
            locked=True,
            lock_reason=reason,
            provenance=provenance,
            access=access,
        )

    spec = await build_simulation_input(db, league_id)
    your_squad = next((m.squad for m in spec.managers if m.entry_id == your_entry), [])
    their_squad = next((m.squad for m in spec.managers if m.entry_id == entry_id), [])
    split = await dossiers.differentials(
        db,
        your_squad=your_squad,
        their_squad=their_squad,
        projections=spec.projections,
        gameweeks=spec.remaining_gameweeks,
    )
    await dossiers.resolve_team_names(db, split)

    profile = (
        await db.execute(
            select(RivalProfile).where(
                RivalProfile.entry_id == entry_id, RivalProfile.season == settings.season
            )
        )
    ).scalar_one_or_none()

    move = await dossiers.best_move_against(db, league_id, your_entry, entry_id)

    return DossierOut(
        league={"id": snapshot.league.id, "name": snapshot.league.name},
        you=you_out,
        rival=rival_out,
        gameweek=result.gameweek,
        deadline_utc=deadline,
        deadline_gameweek=next_gw.id if next_gw else None,
        odds=dossiers.odds_out(odds),
        gameweeks_left=len(result.remaining_gameweeks),
        their_differentials=split.theirs,
        your_differentials=split.yours,
        net_differential_swing=split.net_swing,
        profile=dossiers.profile_out(profile),
        move=move,
        narrative=None,
        locked=False,
        lock_reason=None,
        provenance=provenance,
        access="full",
    )


async def _dossier_access(
    db: AsyncSession, user: User | None, league_id: int, entry_id: int, rival_name: str
) -> tuple[Literal["full", "choose", "locked", "signed_out"], str | None]:
    """Who may see this rival in full, and what to tell everyone else.

    Pro sees every rival. A free account sees one rival in full for the whole
    season — the one it chooses — and the headline odds for the rest. Decided
    here, on the server, so the rival cards, the compare picker and a hand-typed
    URL all get the same answer; the cards once blurred rivals the picker then
    opened in full.
    """
    if user is None:
        return (
            "signed_out",
            "Create a free account and choose one rival to see in full, all season.",
        )

    entitlements = Entitlements(db)
    entitlement, limits = await entitlements.limits_for(user)
    if entitlement.is_pro:
        return "full", None

    chosen = await entitlements.free_rivals(user)
    if (league_id, entry_id) in chosen:
        return "full", None
    if limits.dossiers_per_season is None or len(chosen) < limits.dossiers_per_season:
        return (
            "choose",
            f"Your free plan shows one rival in full, all season. Make it {rival_name}?",
        )

    first = await db.get(Manager, chosen[0][1])
    current = (first.player_name if first else None) or "another rival"
    return (
        "locked",
        f"Your free rival this season is {current}. "
        f"Pro unlocks {rival_name} and every other rival.",
    )


@router.post(
    "/{league_id}/rivals/{entry_id}/free-dossier",
    response_model=FreeRivalOut,
    dependencies=[rate_limit("free_rival")],
)
async def choose_free_rival(
    league_id: int, entry_id: int, user: CurrentUser, db: DbSession
) -> FreeRivalOut:
    """Choose the free plan's one rival for the season.

    A deliberate choice rather than whichever dossier happens to be opened
    first: with a picker listing the whole league, browsing would otherwise
    spend the season's allowance by accident.
    """
    validate_league_id(league_id)
    validate_entry_id(entry_id)
    snapshot = await load_snapshot(db, league_id)
    await dossiers.require_member(snapshot, entry_id)
    if await dossiers.suppressed(db, entry_id):
        raise NotFound("That manager has asked us not to show their data.")
    if user.fpl_entry_id == entry_id:
        raise ValidationError("That is you. Pick a rival to compare against.")

    entitlements = Entitlements(db)
    entitlement, limits = await entitlements.limits_for(user)
    if not entitlement.is_pro:
        await entitlements.choose_free_rival(
            user, league_id, entry_id, limit=limits.dossiers_per_season
        )
    return FreeRivalOut(league_id=league_id, entry_id=entry_id)


# ---------------- tracking ----------------


@router.post(
    "/{league_id}/track",
    response_model=TrackLeagueOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[rate_limit("league_track")],
)
async def track_league(league_id: int, user: CurrentUser, db: DbSession) -> TrackLeagueOut:
    validate_league_id(league_id)
    league = await db.get(League, league_id)
    if league is None:
        raise NotFound("We have not seen that league yet.")

    existing = (
        (await db.execute(select(UserLeague).where(UserLeague.user_id == user.id))).scalars().all()
    )
    if any(link.league_id == league_id for link in existing):
        return TrackLeagueOut(league_id=league_id, name=league.name, is_primary=False, tracked=True)

    _entitlement, limits = await Entitlements(db).limits_for(user)
    if limits.leagues is not None and len(existing) >= limits.leagues:
        raise PaymentRequired(
            f"The free plan tracks {limits.leagues} league. Pro tracks as many as you are in.",
            code="FREE_LEAGUE_LIMIT",
        )

    is_primary = not existing
    db.add(UserLeague(user_id=user.id, league_id=league_id, is_primary=is_primary))
    await db.flush()
    log.info("league.tracked", user_id=str(user.id), league_id=league_id)
    return TrackLeagueOut(
        league_id=league_id, name=league.name, is_primary=is_primary, tracked=True
    )


@router.delete(
    "/{league_id}/track",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[rate_limit("league_track")],
)
async def untrack_league(league_id: int, user: CurrentUser, db: DbSession) -> None:
    validate_league_id(league_id)
    await db.execute(
        delete(UserLeague).where(UserLeague.user_id == user.id, UserLeague.league_id == league_id)
    )


@router.get("/", response_model=list[TrackLeagueOut], dependencies=[rate_limit("me_read")])
async def my_leagues(user: CurrentUser, db: DbSession) -> list[TrackLeagueOut]:
    rows = (
        await db.execute(
            select(UserLeague, League)
            .join(League, League.id == UserLeague.league_id)
            .where(UserLeague.user_id == user.id)
            .order_by(UserLeague.is_primary.desc(), UserLeague.added_at)
        )
    ).all()
    return [
        TrackLeagueOut(
            league_id=link.league_id,
            name=league.name,
            is_primary=link.is_primary,
            tracked=True,
        )
        for link, league in rows
    ]


@router.get(
    "/{league_id}/squad",
    response_model=SquadOut,
    dependencies=[rate_limit("league_read")],
)
async def my_squad(league_id: int, pro: RequirePro, db: DbSession) -> SquadOut:
    """The user's own squad, named, so the simulator can offer a real picker.

    Asking a manager to type a numeric player id would be exactly the kind of
    friction this product exists to remove.
    """
    validate_league_id(league_id)
    await require_tracked_league(db, pro.user, league_id)
    if pro.user.fpl_entry_id is None:
        raise ValidationError(
            "Add your FPL manager ID in your account first.", code="ENTRY_ID_REQUIRED"
        )

    spec = await build_simulation_input(db, league_id)
    me = next((m for m in spec.managers if m.entry_id == pro.user.fpl_entry_id), None)
    if me is None:
        raise NotSimulatedYet("We do not have your squad for this league yet.")
    if not spec.remaining_gameweeks:
        raise ValidationError(
            "The season is over, so there is no deadline left to plan for.",
            code="SEASON_OVER",
        )

    # The lineup for the deadline still ahead, since that is the one a captaincy
    # can change: the real picks when they were made for that gameweek.
    gameweek = spec.decision_gameweek or spec.remaining_gameweeks[0]
    players = await player_lookup(db, me.squad)
    teams = await team_short_names(db)
    locked = (me.locked_xi or {}) if gameweek == spec.remaining_gameweeks[0] else {}

    # Without a locked XI, the best eleven by projection is the working
    # assumption — the same one the simulator itself makes.
    ranked = sorted(
        ((spec.projections.get((pid, gameweek), (0.0, 0.0))[0], pid) for pid in me.squad),
        reverse=True,
    )
    if locked:
        starters = {pid for pid, multiplier in locked.items() if multiplier > 0}
        captain = max(locked, key=lambda pid: locked[pid]) if locked else None
    else:
        starters = {pid for _mu, pid in ranked[:11]}
        captain = ranked[0][1] if ranked else None

    # When the league's captaincy table was built from this same squad, it is
    # the authority on who can take the armband: the simulator answers from that
    # table, so the picker must offer exactly its candidates and nobody else.
    try:
        result, _row = await _simulation_for(db, league_id)
    except NotSimulatedYet:
        result = None
    table = _captaincy_for(result, me.entry_id) if result is not None else None
    if table is not None and table.get("squad") == sorted(set(me.squad)):
        starters = set(table["candidates"])
        captain = table["captain"]

    # Counted by the server, so the page can say how many are really left rather
    # than counting its own clicks from zero on every visit.
    scenarios_used = await Entitlements(db).usage(
        pro.user,
        METRIC_SCENARIO,
        gameweek_period(result.gameweek if result is not None else spec.gameweek),
    )

    rows: list[SquadPlayerOut] = []
    for pid in me.squad:
        player = players.get(pid)
        if player is None:
            continue
        mu, p_start = spec.projections.get((pid, gameweek), (0.0, 0.0))
        rows.append(
            SquadPlayerOut(
                player_id=pid,
                name=player.web_name,
                team=teams.get(player.team_id, "?"),
                position=player.position_name,
                price=player.price_m,
                is_starter=pid in starters,
                is_captain=pid == captain,
                is_vice_captain=False,
                projected_points=round(mu, 2),
                start_probability=round(p_start, 3),
                status=player.status,
                news=player.news,
            )
        )
    rows.sort(key=lambda r: (not r.is_starter, -r.projected_points))

    return SquadOut(
        entry_id=me.entry_id,
        gameweek=gameweek,
        is_locked=bool(locked),
        players=rows,
        bank=None,
        team_value=None,
        scenarios_used=scenarios_used,
        scenarios_allowed=pro.limits.scenarios_per_gameweek,
    )


# ---------------- the Overtake Simulator (Pro) ----------------


@router.post(
    "/{league_id}/simulate",
    response_model=SimulateOut,
    dependencies=[rate_limit("simulate")],
)
async def simulate(
    league_id: int, payload: SimulateRequest, pro: RequirePro, db: DbSession
) -> SimulateOut:
    """Score candidate moves against the baseline, with common random numbers."""
    validate_league_id(league_id)
    await require_tracked_league(db, pro.user, league_id)
    if pro.user.fpl_entry_id is None:
        raise ValidationError(
            "Add your FPL manager ID in your account first so we know which squad is yours.",
            code="ENTRY_ID_REQUIRED",
        )

    snapshot = await load_snapshot(db, league_id)
    if pro.user.fpl_entry_id not in {m.entry_id for m in snapshot.members}:
        raise Forbidden("You are not a member of that league.")

    result, row = await _simulation_for(db, league_id)
    if all(move.type == "captain" for move in payload.moves):
        return await _captaincy_scenarios(db, pro, league_id, payload.moves, result, row)

    gameweek = result.gameweek
    scenarios_used = await Entitlements(db).consume(
        pro.user,
        METRIC_SCENARIO,
        gameweek_period(gameweek),
        limit=pro.limits.scenarios_per_gameweek,
        cost=len(payload.moves),
    )

    incoming = {m.player_in for m in payload.moves if m.player_in is not None}
    spec = await build_simulation_input(db, league_id, candidate_players=incoming)
    me = next((m for m in spec.managers if m.entry_id == pro.user.fpl_entry_id), None)
    if me is None:
        raise NotSimulatedYet("We do not have your squad for this league yet.")

    squad = set(me.squad)
    base_xi = me.locked_xi or {}
    scenarios = [Scenario(key="__baseline__", label="Do nothing")]
    labels = await player_lookup(db, list(incoming | squad))

    for index, move in enumerate(payload.moves):
        if move.type == "captain":
            if move.captain is None or move.captain not in squad:
                raise ValidationError("You can only captain a player in your squad.")
            scenarios.append(
                Scenario(
                    key=f"captain-{move.captain}",
                    label=f"Captain {labels[move.captain].web_name}"
                    if move.captain in labels
                    else "Captain change",
                    xi_override={
                        pid: (2.0 if pid == move.captain else min(1.0, mult))
                        for pid, mult in base_xi.items()
                    }
                    or None,
                )
            )
        else:
            if move.player_in is None or move.player_out is None:
                raise ValidationError("A transfer needs a player in and a player out.")
            if move.player_out not in squad:
                raise ValidationError("You can only transfer out a player you own.")
            if move.player_in in squad:
                raise ValidationError("You already own that player.")
            await _validate_transfer_legality(db, me.squad, move.player_in, move.player_out)
            name_in = labels[move.player_in].web_name if move.player_in in labels else "?"
            name_out = labels[move.player_out].web_name if move.player_out in labels else "?"
            scenarios.append(
                Scenario(
                    key=f"transfer-{index}-{move.player_in}",
                    label=f"{name_out} → {name_in}",
                    player_in=move.player_in,
                    player_out=move.player_out,
                )
            )

    # A transfer changes every remaining gameweek, so it cannot be read from the
    # captaincy table. Off the event loop, so it does not stall other requests.
    run = await asyncio.to_thread(
        Simulator(spec).run,
        user_entry_ids=[pro.user.fpl_entry_id],
        scenarios=scenarios,
        scenario_user=pro.user.fpl_entry_id,
    )
    per_scenario = run.scenario_odds.get(pro.user.fpl_entry_id, {})
    baseline = {str(k): v for k, v in per_scenario.get("__baseline__", {}).items()}

    return SimulateOut(
        baseline=baseline,
        scenarios=[
            {
                "key": s.key,
                "label": s.label,
                "p_above": {str(k): v for k, v in per_scenario.get(s.key, {}).items()},
                "delta": {
                    str(k): round(v - per_scenario["__baseline__"].get(k, 0.0), 4)
                    for k, v in per_scenario.get(s.key, {}).items()
                },
            }
            for s in scenarios
            if s.key != "__baseline__"
        ],
        provenance=await _provenance(db, run, None),
        scenarios_used=scenarios_used,
    )


def _captaincy_for(result: SimulationResult, entry_id: int) -> dict[str, Any] | None:
    """One manager's row of the league's captaincy table, if the run has one."""
    return ((result.captain_odds or {}).get("managers") or {}).get(str(entry_id))


async def _captaincy_scenarios(
    db: AsyncSession,
    pro: ProContext,
    league_id: int,
    moves: list[ScenarioMove],
    result: SimulationResult,
    row: Simulation | None,
) -> SimulateOut:
    """Captaincy scenarios, read from the table the league's run already holds.

    Nothing is simulated per request. The table covers every starter for every
    manager, so a scenario is a lookup rather than 20,000 seasons, and its
    baseline is the league board the user is looking at. The table is rebuilt
    once when it is missing or predates this manager's latest squad.
    """
    you = pro.user.fpl_entry_id
    pick = await dossiers.latest_squad(db, you) if you is not None else None
    if you is None or pick is None:
        raise NotSimulatedYet("We do not have your squad for this league yet.")
    squad = sorted({int(p["element"]) for p in pick.picks})

    captains: list[int] = []
    for move in moves:
        if move.captain is None or move.captain not in squad:
            raise ValidationError("You can only captain a player in your squad.")
        captains.append(move.captain)

    mine = _captaincy_for(result, you)
    if mine is None or mine.get("squad") != squad:
        result, row = await run_and_cache_simulation(db, league_id, force=True)
        mine = _captaincy_for(result, you)
    if mine is None:
        raise NotSimulatedYet("We do not have your squad for this league yet.")

    options = dict(zip(mine["candidates"], mine["p"], strict=True))
    if any(captain not in options for captain in captains):
        raise ValidationError("The armband can only go on one of your starting eleven.")

    scenarios_used = await Entitlements(db).consume(
        pro.user,
        METRIC_SCENARIO,
        gameweek_period(result.gameweek),
        limit=pro.limits.scenarios_per_gameweek,
        cost=len(captains),
    )

    entries: list[int] = (result.captain_odds or {}).get("entries") or []
    baseline = {str(rid): odds.p_above for rid, odds in result.odds.get(you, {}).items()}
    labels = await player_lookup(db, captains)
    scenarios: list[dict[str, Any]] = []
    for captain in captains:
        p_above = {
            str(entries[index]): basis_points / 10_000
            for index, basis_points in enumerate(options[captain])
            if basis_points >= 0
        }
        player = labels.get(captain)
        scenarios.append(
            {
                "key": f"captain-{captain}",
                "label": f"Captain {player.web_name}" if player else "Captain change",
                "p_above": p_above,
                "delta": {rid: round(p - baseline.get(rid, 0.0), 4) for rid, p in p_above.items()},
            }
        )

    return SimulateOut(
        baseline=baseline,
        scenarios=scenarios,
        provenance=await _provenance(db, result, row),
        scenarios_used=scenarios_used,
    )


async def _validate_transfer_legality(
    db: AsyncSession, squad: list[int], player_in: int, player_out: int
) -> None:
    """Squad legality: same position, and no more than three from one club.

    Budget is deliberately not enforced here — we do not know a manager's true
    bank reliably enough to reject a move on it, and a wrong rejection is worse
    than an optimistic projection. The UI states the price difference instead.
    """
    players = await player_lookup(db, [*squad, player_in])
    incoming = players.get(player_in)
    outgoing = players.get(player_out)
    if incoming is None or outgoing is None:
        raise ValidationError("We do not recognise one of those players.")
    if incoming.position != outgoing.position:
        raise ValidationError(
            "FPL transfers have to be like for like. "
            f"{incoming.web_name} is a {incoming.position_name} and "
            f"{outgoing.web_name} is a {outgoing.position_name}."
        )
    new_squad = [p for p in squad if p != player_out] + [player_in]
    per_club: dict[int, int] = {}
    for pid in new_squad:
        player = players.get(pid)
        if player is not None:
            per_club[player.team_id] = per_club.get(player.team_id, 0) + 1
    if any(count > 3 for count in per_club.values()):
        raise ValidationError("That would give you four players from one club.")
