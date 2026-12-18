"""API contract tests, exercised through the real ASGI app.

These are written as user journeys, because that is how the failures that
matter actually present: a free user seeing a Pro byte, a signed-out visitor
hitting a wall before the value, a rate limit that does not hold.
"""

from __future__ import annotations

from typing import ClassVar

import pytest
from sqlalchemy import delete, select

from overtake.core.security import CSRF_COOKIE_NAME, SESSION_COOKIE_NAME
from overtake.models import AuthToken, Session, User


@pytest.fixture
async def league(seeded, api, sessionmaker):
    """A seeded league, and the harness pointed at one of its managers."""
    return seeded


class TestHealth:
    async def test_health_reports_status(self, api, seeded):
        response = await api.get("/health")
        assert response.status_code == 200
        body = response.json()
        assert body["database"] is True
        assert body["environment"] == "test"
        assert body["current_gameweek"] == seeded.current_gw

    async def test_security_headers_are_present(self, api, seeded):
        response = await api.get("/health")
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["X-Frame-Options"] == "DENY"
        assert response.headers["Cache-Control"] == "no-store"
        assert response.headers["X-Request-Id"]


class TestPublicLeagueBoard:
    """The free hook. It must work with no account at all."""

    async def test_a_stranger_can_see_real_probabilities(self, api, league):
        response = await api.get(f"/leagues/{league.league_id}")
        assert response.status_code == 200
        body = response.json()
        assert body["league"]["name"] == "The Lads"
        assert len(body["rows"]) == 9
        assert all(0.0 <= row["p_win"] <= 1.0 for row in body["rows"])

    async def test_passing_your_entry_id_adds_the_odds_column(self, api, league):
        you = league.entry_ids[3]
        response = await api.get(f"/leagues/{league.league_id}?entry={you}")
        body = response.json()
        assert body["you"] == you
        mine = [r for r in body["rows"] if r["is_you"]]
        assert len(mine) == 1
        rivals = [r for r in body["rows"] if not r["is_you"]]
        assert all(r["odds_vs_you"] is not None for r in rivals)
        assert body["catchable_count"] is not None

    async def test_provenance_is_published_with_the_numbers(self, api, league):
        """Trust is the whole business: every number must be auditable."""
        body = (await api.get(f"/leagues/{league.league_id}")).json()
        provenance = body["provenance"]
        assert provenance["n_sims"] > 0
        assert provenance["seed"] is not None
        assert provenance["model_version"]

    async def test_freshness_is_reported_never_silently_stale(self, api, league):
        body = (await api.get(f"/leagues/{league.league_id}")).json()
        assert "is_stale" in body["freshness"]
        assert body["freshness"]["league_synced_at"] is not None

    async def test_a_league_fpl_does_not_have_is_404_and_says_so(self, api, league):
        response = await api.get("/leagues/424242")
        assert response.status_code == 404
        assert "FPL" in response.json()["error"]["message"]

    async def test_invalid_league_id_is_rejected(self, api, league):
        assert (await api.get("/leagues/0")).status_code == 400
        assert (await api.get("/leagues/-5")).status_code == 400

    async def test_the_global_league_is_refused(self, api, league, sessionmaker):
        from overtake.models import League

        async with sessionmaker() as session:
            row = await session.get(League, league.league_id)
            row.is_public_global = True
            await session.commit()
        response = await api.get(f"/leagues/{league.league_id}")
        assert response.status_code == 400
        assert "mini-league" in response.json()["error"]["message"]


class TestDossier:
    async def test_a_signed_out_visitor_gets_the_headline_only(self, api, league):
        """The odds are on the public board already; the analysis behind them is not free."""
        you, rival = league.entry_ids[4], league.entry_ids[0]
        response = await api.get(f"/leagues/{league.league_id}/rivals/{rival}/dossier?you={you}")
        assert response.status_code == 200
        body = response.json()
        assert body["access"] == "signed_out"
        assert body["odds"]["p_above"] is not None
        assert body["their_differentials"] == []
        assert body["your_differentials"] == []
        assert body["move"] is None
        assert body["locked"] is True
        assert "account" in body["lock_reason"].lower()

    async def test_differentials_are_split_both_ways(self, api, league):
        await api.sign_in()
        await api.make_pro()
        you, rival = league.entry_ids[4], league.entry_ids[0]
        body = (
            await api.get(f"/leagues/{league.league_id}/rivals/{rival}/dossier?you={you}")
        ).json()
        assert body["access"] == "full"
        assert isinstance(body["their_differentials"], list)
        assert isinstance(body["your_differentials"], list)
        assert "net_differential_swing" in body
        for row in body["their_differentials"]:
            assert row["name"]
            assert row["ep_remaining"] >= 0

    async def test_comparing_yourself_to_yourself_is_rejected(self, api, league):
        you = league.entry_ids[0]
        response = await api.get(f"/leagues/{league.league_id}/rivals/{you}/dossier?you={you}")
        assert response.status_code == 400

    async def test_a_manager_outside_the_league_is_404(self, api, league):
        you = league.entry_ids[0]
        response = await api.get(f"/leagues/{league.league_id}/rivals/999999/dossier?you={you}")
        assert response.status_code == 404

    async def test_without_an_entry_id_we_ask_for_one(self, api, league):
        rival = league.entry_ids[0]
        response = await api.get(f"/leagues/{league.league_id}/rivals/{rival}/dossier")
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "ENTRY_ID_REQUIRED"

    async def test_a_suppressed_manager_is_not_rendered(self, api, league, sessionmaker):
        """A non-user can ask for their public data to be removed."""
        from datetime import UTC, datetime

        from overtake.models import Manager

        rival = league.entry_ids[0]
        async with sessionmaker() as session:
            manager = await session.get(Manager, rival)
            manager.suppressed_at = datetime.now(UTC)
            await session.commit()

        response = await api.get(
            f"/leagues/{league.league_id}/rivals/{rival}/dossier?you={league.entry_ids[1]}"
        )
        assert response.status_code == 404


class TestAuth:
    async def test_magic_link_flow_end_to_end(self, api, seeded, sessionmaker):
        response = await api.post("/auth/magic-link", json={"email": "marcus@example.com"})
        assert response.status_code == 202

        async with sessionmaker() as session:
            token_row = (await session.execute(select(AuthToken))).scalars().first()
            user = (await session.execute(select(User))).scalars().first()
        assert token_row is not None
        assert user is not None and user.email == "marcus@example.com"

        await api.sign_in()
        me = await api.get("/me")
        assert me.status_code == 200
        assert me.json()["user"]["email"] == "marcus@example.com"

    async def test_the_emailed_link_is_a_url_that_actually_resolves(
        self, api, seeded, sessionmaker
    ):
        """The link in the email must hit a real route.

        It pointed at `{web}/auth/callback` for a while, which exists on
        neither service — every sign-in email led to a 404, and no test noticed
        because they all built the callback URL themselves.
        """
        from overtake.core.config import settings
        from overtake.services.auth_service import API_CALLBACK_PATH, AuthService

        async with sessionmaker() as session:
            link = await AuthService(session).request_magic_link("real@example.com")
            url = link.url()
            token = link.token
            await session.commit()

        assert url.startswith(settings.web_base_url.rstrip("/"))
        assert API_CALLBACK_PATH in url

        # The path in the email, fed to the API exactly as written, must work.
        path = url.removeprefix(settings.web_base_url.rstrip("/"))
        response = await api.http.get(path, follow_redirects=False)
        assert response.status_code == 303, f"the emailed link 404s: {path}"
        assert "/app" in response.headers["location"]
        assert token in url

    async def test_a_magic_link_works_only_once(self, api, seeded, sessionmaker):
        from overtake.services.auth_service import AuthService

        async with sessionmaker() as session:
            link = await AuthService(session).request_magic_link("once@example.com")
            token = link.token
            await session.commit()

        first = await api.http.get(api.url(f"/auth/callback?token={token}"))
        assert first.status_code == 303
        assert "/app" in first.headers["location"]

        second = await api.http.get(api.url(f"/auth/callback?token={token}"))
        assert second.status_code == 303
        assert "error=link_invalid" in second.headers["location"]

    async def test_the_code_signs_in_the_device_that_types_it(self, api, seeded, sessionmaker):
        """The link signs in whatever opens it; the code signs in this browser.

        Ask on a desktop, read the mail on a phone, and tapping the link leaves
        the desktop signed out. Typing the code is what fixes that.
        """
        from overtake.services.auth_service import AuthService

        async with sessionmaker() as session:
            link = await AuthService(session).request_magic_link("code@example.com")
            code = link.code
            await session.commit()

        # Spaced exactly as the email prints it, to prove formatting is tolerated.
        response = await api.post(
            "/auth/verify-code",
            json={"email": "code@example.com", "code": f"{code[:3]} {code[3:]}"},
        )
        assert response.status_code == 200

        me = await api.get("/me")
        assert me.status_code == 200
        assert me.json()["user"]["email"] == "code@example.com"

    async def test_the_code_and_the_link_are_the_same_single_use(self, api, seeded, sessionmaker):
        """Signing in with one must retire the other; they share a token."""
        from overtake.services.auth_service import AuthService

        async with sessionmaker() as session:
            link = await AuthService(session).request_magic_link("both@example.com")
            code, token = link.code, link.token
            await session.commit()

        assert (
            await api.post("/auth/verify-code", json={"email": "both@example.com", "code": code})
        ).status_code == 200

        followed = await api.http.get(api.url(f"/auth/callback?token={token}"))
        assert followed.status_code == 303
        assert "error=link_invalid" in followed.headers["location"], (
            "the emailed link still worked after its code had been used"
        )

    async def test_a_wrong_code_does_not_sign_you_in(self, api, seeded, sessionmaker):
        from overtake.services.auth_service import AuthService

        async with sessionmaker() as session:
            link = await AuthService(session).request_magic_link("wrong@example.com")
            code = link.code
            await session.commit()

        wrong = "000000" if code != "000000" else "111111"
        response = await api.post(
            "/auth/verify-code", json={"email": "wrong@example.com", "code": wrong}
        )
        assert response.status_code == 401
        assert (await api.get("/me")).status_code == 401

    async def test_the_code_dies_after_five_wrong_guesses(self, api, seeded, sessionmaker):
        """Six digits is only a million guesses, so the attempts must be capped."""
        from overtake.services.auth_service import AuthService

        async with sessionmaker() as session:
            link = await AuthService(session).request_magic_link("brute@example.com")
            code = link.code
            await session.commit()

        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5):
            assert (
                await api.post(
                    "/auth/verify-code", json={"email": "brute@example.com", "code": wrong}
                )
            ).status_code == 401

        after = await api.post(
            "/auth/verify-code", json={"email": "brute@example.com", "code": code}
        )
        assert after.status_code == 401, "the real code still worked after five wrong guesses"

    async def test_an_unknown_address_is_refused_in_exactly_the_same_words(
        self, api, seeded, sessionmaker
    ):
        """Otherwise this endpoint answers "is this person registered?"."""
        from overtake.services.auth_service import AuthService

        async with sessionmaker() as session:
            link = await AuthService(session).request_magic_link("known@example.com")
            code = link.code
            await session.commit()

        wrong = "000000" if code != "000000" else "111111"
        registered = await api.post(
            "/auth/verify-code", json={"email": "known@example.com", "code": wrong}
        )
        unknown = await api.post(
            "/auth/verify-code", json={"email": "nobody@example.com", "code": wrong}
        )
        assert registered.status_code == unknown.status_code == 401
        assert registered.json()["error"]["message"] == unknown.json()["error"]["message"]

    async def test_an_unknown_token_is_rejected(self, api, seeded):
        response = await api.http.get(api.url("/auth/callback?token=not-a-real-token"))
        assert "error=link_invalid" in response.headers["location"]

    async def test_tokens_are_stored_only_as_hashes(self, api, seeded, sessionmaker):
        from overtake.services.auth_service import AuthService

        async with sessionmaker() as session:
            link = await AuthService(session).request_magic_link("hash@example.com")
            await session.commit()
            rows = (await session.execute(select(AuthToken))).scalars().all()
        assert all(link.token.encode() not in row.token_hash for row in rows)
        assert all(len(row.token_hash) == 32 for row in rows)

    async def test_sessions_are_stored_only_as_hashes(self, api, seeded, sessionmaker):
        await api.sign_in()
        cookie = api.http.cookies.get(SESSION_COOKIE_NAME)
        async with sessionmaker() as session:
            rows = (await session.execute(select(Session))).scalars().all()
        assert rows
        assert all(cookie.encode() not in row.token_hash for row in rows)

    async def test_the_session_cookie_is_httponly_and_samesite(self, api, seeded):
        response = await api.sign_in()
        session_header = next(
            h for h in response.headers.get_list("set-cookie") if h.startswith(SESSION_COOKIE_NAME)
        )
        assert "HttpOnly" in session_header
        assert "samesite=lax" in session_header.lower()

    async def test_the_callback_will_not_redirect_off_site(self, api, seeded, sessionmaker):
        """An open redirect on a sign-in link is a phishing primitive."""
        from overtake.services.auth_service import AuthService

        async with sessionmaker() as session:
            link = await AuthService(session).request_magic_link("evil@example.com")
            token = link.token
            await session.commit()

        response = await api.http.get(
            api.url(f"/auth/callback?token={token}&next=https://evil.example")
        )
        assert "evil.example" not in response.headers["location"]

    async def test_under_13s_cannot_create_an_account(self, api, seeded):
        response = await api.post(
            "/auth/magic-link", json={"email": "kid@example.com", "age_band": "under13"}
        )
        assert response.status_code == 400
        assert "13" in response.json()["error"]["message"]

    async def test_marketing_consent_is_ignored_for_minors(self, api, seeded, sessionmaker):
        await api.post(
            "/auth/magic-link",
            json={
                "email": "teen@example.com",
                "age_band": "13_15",
                "marketing_opt_in": True,
            },
        )
        async with sessionmaker() as session:
            user = (
                await session.execute(select(User).where(User.email == "teen@example.com"))
            ).scalar_one()
        assert user.marketing_opt_in is False
        assert user.can_receive_marketing is False

    async def test_logout_revokes_the_session(self, api, seeded):
        await api.sign_in()
        assert (await api.get("/me")).status_code == 200
        assert (await api.post("/auth/logout")).status_code == 204
        assert (await api.get("/me")).status_code == 401

    async def test_me_requires_a_session(self, api, seeded):
        assert (await api.get("/me")).status_code == 401


class TestCsrf:
    async def test_a_mutating_request_without_the_token_is_refused(self, api, seeded):
        await api.sign_in()
        response = await api.post("/auth/logout", csrf=False)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "CSRF_FAILED"

    async def test_a_mismatched_token_is_refused(self, api, seeded):
        await api.sign_in()
        response = await api.post("/auth/logout", csrf=False, headers={"X-Overtake-CSRF": "wrong"})
        assert response.status_code == 403

    async def test_the_csrf_cookie_is_readable_by_the_client(self, api, seeded):
        """Double-submit needs the client to echo it back, so it is not HttpOnly."""
        response = await api.sign_in()
        csrf_header = next(
            h for h in response.headers.get_list("set-cookie") if h.startswith(CSRF_COOKIE_NAME)
        )
        assert "HttpOnly" not in csrf_header
        session_header = next(
            h for h in response.headers.get_list("set-cookie") if h.startswith(SESSION_COOKIE_NAME)
        )
        assert "HttpOnly" in session_header

    async def test_safe_methods_do_not_need_a_token(self, api, seeded):
        await api.sign_in()
        api.csrf = None
        assert (await api.get("/me")).status_code == 200


class TestProfile:
    async def test_setting_an_fpl_entry_id(self, api, league):
        await api.sign_in()
        response = await api.patch("/me", json={"fpl_entry_id": league.entry_ids[0]})
        assert response.status_code == 200
        assert response.json()["user"]["fpl_entry_id"] == league.entry_ids[0]

    async def test_an_entry_id_cannot_be_claimed_twice(self, api, league):
        await api.sign_in("first@example.com")
        await api.patch("/me", json={"fpl_entry_id": league.entry_ids[0]})
        await api.post("/auth/logout")

        await api.sign_in("second@example.com")
        response = await api.patch("/me", json={"fpl_entry_id": league.entry_ids[0]})
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "ENTRY_ID_IN_USE"

    async def test_display_names_are_sanitised(self, api, seeded):
        await api.sign_in()
        response = await api.patch("/me", json={"display_name": "  Marcus‮  "})
        assert response.json()["user"]["display_name"] == "Marcus"

    async def test_export_returns_everything_we_hold(self, api, league):
        await api.sign_in()
        await api.track(league.league_id)
        response = await api.get("/me/export")
        assert response.status_code == 200
        assert "attachment" in response.headers["content-disposition"]
        body = response.json()
        assert body["account"]["email"] == "marcus@example.com"
        assert len(body["tracked_leagues"]) == 1

    async def test_deletion_ends_access_immediately(self, api, seeded, sessionmaker):
        await api.sign_in()
        response = await api.delete("/me", json={"confirm": True})
        assert response.status_code == 202

        async with sessionmaker() as session:
            user = (
                await session.execute(select(User).where(User.email == "marcus@example.com"))
            ).scalar_one()
        assert user.deleted_at is not None
        assert (await api.get("/me")).status_code == 401

    async def test_deletion_must_be_confirmed(self, api, seeded):
        await api.sign_in()
        assert (await api.delete("/me", json={"confirm": False})).status_code == 400


class TestEntitlements:
    """A free user must be blocked from every Pro route. Exhaustively."""

    PRO_GET_ROUTES: ClassVar = ["/leagues/{league}/brief"]
    PRO_POST_ROUTES: ClassVar = [
        ("/leagues/{league}/brief/regenerate", {}),
        ("/leagues/{league}/simulate", {"moves": [{"type": "captain", "captain": 1}]}),
        ("/leagues/{league}/ask", {"message": "who can I catch?"}),
    ]

    async def test_a_free_user_is_blocked_from_every_pro_route(self, api, league):
        await api.sign_in()
        await api.track(league.league_id)
        await api.set_entry_id(league.entry_ids[0])

        for path in self.PRO_GET_ROUTES:
            response = await api.get(path.format(league=league.league_id))
            assert response.status_code == 402, path
            assert response.json()["error"]["code"] == "UPGRADE_REQUIRED"

        for path, body in self.PRO_POST_ROUTES:
            response = await api.post(path.format(league=league.league_id), json=body)
            assert response.status_code == 402, path

    async def test_a_signed_out_visitor_gets_401_not_402(self, api, league):
        """Order matters: authentication is checked before payment."""
        response = await api.get(f"/leagues/{league.league_id}/brief")
        assert response.status_code == 401

    async def test_pro_unlocks_the_brief(self, api, league):
        await api.sign_in()
        await api.make_pro()
        await api.track(league.league_id)
        await api.set_entry_id(league.entry_ids[0])

        response = await api.get(f"/leagues/{league.league_id}/brief")
        assert response.status_code == 200
        body = response.json()
        assert body["content"]["headline"]
        # No LLM key is configured in tests, so this must be the template.
        assert body["is_fallback"] is True

    async def test_a_free_account_chooses_one_rival_for_the_season(self, api, league):
        """One rival in full, chosen on purpose; the headline odds for everyone else —
        whether the dossier is reached from a card, the picker or a typed URL."""
        await api.sign_in()
        you, first, second = league.entry_ids[4], league.entry_ids[0], league.entry_ids[1]
        await api.set_entry_id(you)

        def dossier(rival: int) -> str:
            return f"/leagues/{league.league_id}/rivals/{rival}/dossier?you={you}"

        # Opening dossiers spends nothing: the choice is explicit.
        for _ in range(2):
            browsing = (await api.get(dossier(first))).json()
            assert browsing["access"] == "choose"
            assert browsing["their_differentials"] == []
            assert browsing["move"] is None

        chose = await api.post(f"/leagues/{league.league_id}/rivals/{first}/free-dossier")
        assert chose.status_code == 200, chose.text

        full = (await api.get(dossier(first))).json()
        assert full["access"] == "full"
        assert full["move"] is not None

        other = (await api.get(dossier(second))).json()
        assert other["access"] == "locked"
        assert other["their_differentials"] == []
        assert other["move"] is None
        assert "Pro" in other["lock_reason"]

        refused = await api.post(f"/leagues/{league.league_id}/rivals/{second}/free-dossier")
        assert refused.status_code == 402
        assert refused.json()["error"]["code"] == "FREE_DOSSIER_LIMIT"

        assert (await api.get(dossier(first))).json()["access"] == "full", "it lasts the season"
        me = (await api.get("/me")).json()
        assert me["free_rivals"] == [{"league_id": league.league_id, "entry_id": first}]
        assert me["usage"]["dossiers_this_season"] == 1

    async def test_choosing_a_free_rival_needs_an_account(self, api, league):
        rival = league.entry_ids[0]
        response = await api.post(
            f"/leagues/{league.league_id}/rivals/{rival}/free-dossier", csrf=False
        )
        assert response.status_code == 401

    async def test_pro_unlocks_every_dossier(self, api, league):
        await api.sign_in()
        await api.make_pro()
        await api.set_entry_id(league.entry_ids[4])
        you = league.entry_ids[4]
        for rival in league.entry_ids[:3]:
            if rival == you:
                continue
            body = (
                await api.get(f"/leagues/{league.league_id}/rivals/{rival}/dossier?you={you}")
            ).json()
            assert body["access"] == "full"
            assert body["locked"] is False
            assert body["move"] is not None

    async def test_a_free_user_can_track_only_one_league(self, api, league, sessionmaker):
        from overtake.models import League

        async with sessionmaker() as session:
            session.add(League(id=999001, name="Second League", size=4))
            await session.commit()

        await api.sign_in()
        assert (await api.post(f"/leagues/{league.league_id}/track")).status_code == 201
        second = await api.post("/leagues/999001/track")
        assert second.status_code == 402
        assert second.json()["error"]["code"] == "FREE_LEAGUE_LIMIT"


def _writer_configured(monkeypatch) -> None:
    """Pretend an AI writer is set up. With no real provider behind it, any
    attempt to use it still falls back to the template."""
    from overtake.llm.provider import LlmClient

    monkeypatch.setattr(LlmClient, "configured", property(lambda _self: True))


async def _spend_rewrites(api, gameweek: int, count: int, email: str = "marcus@example.com"):
    from datetime import UTC, datetime

    from overtake.models import UsageCounter

    async with api.sessionmaker() as session:
        user = (await session.execute(select(User).where(User.email == email))).scalar_one()
        session.add(
            UsageCounter(
                user_id=user.id,
                period=f"gw{gameweek}",
                metric="brief_regen",
                count=count,
                updated_at=datetime.now(UTC),
            )
        )
        await session.commit()


class TestBrief:
    async def _pro_with_brief(self, api, league) -> dict:
        await api.sign_in()
        await api.make_pro()
        await api.track(league.league_id)
        await api.set_entry_id(league.entry_ids[0])
        response = await api.get(f"/leagues/{league.league_id}/brief")
        assert response.status_code == 200, response.text
        return response.json()

    async def test_a_stored_brief_is_served_without_rebuilding_it(self, api, league, monkeypatch):
        """Opening the brief used to re-run the whole analysis every time."""
        first = await self._pro_with_brief(api, league)

        async def no_rebuild(*_args, **_kwargs):
            raise AssertionError("a stored brief must not rebuild its payload")

        monkeypatch.setattr("overtake.routes.briefs._payload_for", no_rebuild)
        second = await api.get(f"/leagues/{league.league_id}/brief")
        assert second.status_code == 200, second.text
        assert second.json()["content"] == first["content"]

    async def test_without_an_ai_writer_rewrite_is_neither_offered_nor_charged(self, api, league):
        brief = await self._pro_with_brief(api, league)
        assert brief["can_regenerate"] is False

        response = await api.post(f"/leagues/{league.league_id}/brief/regenerate")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "REWRITE_UNAVAILABLE"

        after = (await api.get(f"/leagues/{league.league_id}/brief")).json()
        assert after["regenerations_used"] == 0
        assert after["content"] == brief["content"]

    async def test_a_spent_allowance_is_refused_before_any_work(self, api, league, monkeypatch):
        brief = await self._pro_with_brief(api, league)
        _writer_configured(monkeypatch)
        await _spend_rewrites(api, brief["gameweek"], brief["regenerations_allowed"])

        async def no_work(*_args, **_kwargs):
            raise AssertionError("a refused rewrite must not build the payload")

        monkeypatch.setattr("overtake.routes.briefs._payload_for", no_work)
        response = await api.post(f"/leagues/{league.league_id}/brief/regenerate")
        assert response.status_code == 402
        assert response.json()["error"]["code"] == "REGENERATION_LIMIT"

    async def test_a_rewrite_that_falls_back_changes_nothing(self, api, league, monkeypatch):
        brief = await self._pro_with_brief(api, league)
        _writer_configured(monkeypatch)

        response = await api.post(f"/leagues/{league.league_id}/brief/regenerate")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "REWRITE_FAILED"

        after = (await api.get(f"/leagues/{league.league_id}/brief")).json()
        assert after["regenerations_used"] == 0
        assert after["content"] == brief["content"]

    async def test_a_real_rewrite_replaces_the_brief_and_uses_one(self, api, league, monkeypatch):
        brief = await self._pro_with_brief(api, league)
        _writer_configured(monkeypatch)
        from overtake.llm.brief import BriefGenerator, GenerationResult

        async def rewritten(_self, _payload, **_kwargs):
            return GenerationResult(
                content={**brief["content"], "headline": "The same numbers, a fresh angle."},
                is_fallback=False,
                prompt_version="test",
                model="test-model",
            )

        monkeypatch.setattr(BriefGenerator, "generate", rewritten)
        response = await api.post(f"/leagues/{league.league_id}/brief/regenerate")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["content"]["headline"] == "The same numbers, a fresh angle."
        assert body["is_fallback"] is False
        assert body["regenerations_used"] == 1

    async def test_a_template_brief_keeps_up_with_the_simulation(self, api, league, sessionmaker):
        """A template only restates the numbers, so when they move it has to as well."""
        from datetime import UTC, datetime

        from overtake.models import Brief

        first = await self._pro_with_brief(api, league)
        async with sessionmaker() as session:
            brief = (await session.execute(select(Brief))).scalar_one()
            # As if written from a run the league has since replaced.
            brief.simulation_id = None
            brief.content = {**brief.content, "headline": "Odds from an older run."}
            brief.emailed_at = datetime.now(UTC)
            await session.commit()

        body = (await api.get(f"/leagues/{league.league_id}/brief")).json()
        assert body["content"]["headline"] == first["content"]["headline"]
        assert body["simulation_id"] is not None

        async with sessionmaker() as session:
            brief = (await session.execute(select(Brief))).scalar_one()
        assert brief.emailed_at is not None, "a refreshed brief must not be emailed again"

    async def test_a_template_brief_in_older_wording_is_rewritten(self, api, league, sessionmaker):
        """Changing what the template says must reach briefs already stored."""
        from overtake.models import Brief

        first = await self._pro_with_brief(api, league)
        async with sessionmaker() as session:
            brief = (await session.execute(select(Brief))).scalar_one()
            brief.validation = {"fallback_reason": "no_provider"}  # before template versions
            brief.content = {**brief.content, "headline": "Wording the template no longer uses."}
            await session.commit()

        body = (await api.get(f"/leagues/{league.league_id}/brief")).json()
        assert body["content"]["headline"] == first["content"]["headline"]

    async def test_a_brief_from_the_ai_writer_stays_as_written(self, api, league, sessionmaker):
        from overtake.models import Brief

        await self._pro_with_brief(api, league)
        async with sessionmaker() as session:
            brief = (await session.execute(select(Brief))).scalar_one()
            brief.is_fallback = False
            brief.simulation_id = None
            brief.content = {**brief.content, "headline": "Written by the AI writer."}
            await session.commit()

        body = (await api.get(f"/leagues/{league.league_id}/brief")).json()
        assert body["content"]["headline"] == "Written by the AI writer."


class TestOwnership:
    async def test_pro_routes_require_tracking_the_league(self, api, league, sessionmaker):
        """Leagues are public; the paid analysis of one is not."""
        from overtake.models import League

        async with sessionmaker() as session:
            session.add(League(id=999002, name="Someone Else's League", size=4))
            await session.commit()

        await api.sign_in()
        await api.make_pro()
        await api.set_entry_id(league.entry_ids[0])

        response = await api.get("/leagues/999002/brief")
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "LEAGUE_NOT_TRACKED"


class TestSimulator:
    async def _squad(self, api, league) -> list[dict]:
        await api.sign_in()
        await api.make_pro()
        await api.track(league.league_id)
        await api.set_entry_id(league.entry_ids[0])
        response = await api.get(f"/leagues/{league.league_id}/squad")
        assert response.status_code == 200, response.text
        return response.json()["players"]

    async def test_a_captain_scenario_returns_deltas(self, api, league):
        players = await self._squad(api, league)
        captain = next(p["player_id"] for p in players if p["is_starter"] and not p["is_captain"])

        response = await api.post(
            f"/leagues/{league.league_id}/simulate",
            json={"moves": [{"type": "captain", "captain": captain}]},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["baseline"]
        assert len(body["scenarios"]) == 1
        scenario = body["scenarios"][0]
        assert scenario["delta"]
        assert set(scenario["p_above"]) == set(body["baseline"])

    async def test_a_captain_scenario_runs_no_simulation(self, api, league, monkeypatch):
        """It is read from the league's captaincy table — the whole speed fix."""
        players = await self._squad(api, league)
        captain = next(p["player_id"] for p in players if p["is_starter"] and not p["is_captain"])

        def no_simulation(*_args, **_kwargs):
            raise AssertionError("a captaincy scenario must not run the simulator")

        monkeypatch.setattr("overtake.engine.simulator.Simulator.run", no_simulation)
        response = await api.post(
            f"/leagues/{league.league_id}/simulate",
            json={"moves": [{"type": "captain", "captain": captain}]},
        )
        assert response.status_code == 200, response.text

    async def test_the_allowance_is_counted_by_the_server(self, api, league):
        """The page used to count its own clicks, and showed 10 left with none left."""
        players = await self._squad(api, league)
        squad_url = f"/leagues/{league.league_id}/squad"
        before = (await api.get(squad_url)).json()
        assert before["scenarios_used"] == 0
        assert before["scenarios_allowed"] > 0

        captain = next(p["player_id"] for p in players if p["is_starter"] and not p["is_captain"])
        ran = await api.post(
            f"/leagues/{league.league_id}/simulate",
            json={"moves": [{"type": "captain", "captain": captain}]},
        )
        assert ran.json()["scenarios_used"] == 1
        assert (await api.get(squad_url)).json()["scenarios_used"] == 1

    async def test_the_picker_offers_exactly_the_starting_eleven(self, api, league):
        players = await self._squad(api, league)
        assert sum(p["is_starter"] for p in players) >= 11
        assert sum(p["is_captain"] for p in players) == 1

    async def test_a_bench_player_cannot_take_the_armband(self, api, league):
        players = await self._squad(api, league)
        bench = next(p["player_id"] for p in players if not p["is_starter"])

        response = await api.post(
            f"/leagues/{league.league_id}/simulate",
            json={"moves": [{"type": "captain", "captain": bench}]},
        )
        assert response.status_code == 400
        assert "starting eleven" in response.json()["error"]["message"]

    async def test_captaining_a_player_you_do_not_own_is_rejected(self, api, league):
        await api.sign_in()
        await api.make_pro()
        await api.track(league.league_id)
        await api.set_entry_id(league.entry_ids[0])

        response = await api.post(
            f"/leagues/{league.league_id}/simulate",
            json={"moves": [{"type": "captain", "captain": 999999}]},
        )
        assert response.status_code == 400

    async def test_too_many_moves_is_rejected(self, api, league):
        await api.sign_in()
        await api.make_pro()
        await api.track(league.league_id)
        await api.set_entry_id(league.entry_ids[0])

        response = await api.post(
            f"/leagues/{league.league_id}/simulate",
            json={"moves": [{"type": "captain", "captain": i} for i in range(1, 12)]},
        )
        assert response.status_code == 400


class TestPublicSeoRoutes:
    async def test_a_player_page_carries_our_own_projection(self, api, league, sessionmaker):
        from overtake.models import Player

        async with sessionmaker() as session:
            player = (await session.execute(select(Player))).scalars().first()
            slug = player.slug

        response = await api.get(f"/players/{slug}")
        assert response.status_code == 200
        body = response.json()
        assert body["player"]["slug"] == slug
        # The quality gate: a number that exists nowhere else.
        assert body["projection"]["expected_points_next_6"] is not None
        assert "accuracy" in body

    async def test_an_unknown_player_is_404(self, api, league):
        assert (await api.get("/players/not-a-real-player")).status_code == 404

    async def test_a_gameweek_page_has_fixtures_and_differentials(self, api, league):
        response = await api.get(f"/gameweeks/{league.current_gw}")
        assert response.status_code == 200
        body = response.json()
        assert body["fixtures"]
        assert "differentials" in body
        assert "captain_picks" in body

    async def test_an_out_of_range_gameweek_is_rejected(self, api, league):
        assert (await api.get("/gameweeks/99")).status_code == 400

    async def test_season_meta_drives_the_countdown(self, api, league):
        body = (await api.get("/meta/season")).json()
        assert body["current_gameweek"] == league.current_gw
        assert body["players_tracked"] > 0


class TestAnalytics:
    async def test_a_known_event_is_recorded(self, api, league, sessionmaker):
        from overtake.models import AnalyticsEvent

        response = await api.post(
            "/analytics/event", json={"name": "aha_reached", "props": {"league": 1}}
        )
        assert response.status_code == 204
        async with sessionmaker() as session:
            rows = (await session.execute(select(AnalyticsEvent))).scalars().all()
        assert [r.name for r in rows] == ["aha_reached"]

    async def test_an_unknown_event_is_dropped_silently(self, api, league, sessionmaker):
        from overtake.models import AnalyticsEvent

        response = await api.post("/analytics/event", json={"name": "probe_for_secrets"})
        assert response.status_code == 204
        async with sessionmaker() as session:
            rows = (await session.execute(select(AnalyticsEvent))).scalars().all()
        assert rows == []

    async def test_the_funnel_is_admin_only(self, api, league):
        assert (await api.get("/analytics/funnel")).status_code == 403
        await api.sign_in()
        assert (await api.get("/analytics/funnel")).status_code == 403


class TestErrorShape:
    async def test_errors_carry_a_code_and_an_id_to_quote(self, api, league):
        response = await api.get("/leagues/424242")
        body = response.json()["error"]
        assert body["code"] == "NOT_FOUND"
        assert body["error_id"]
        assert "message" in body

    async def test_validation_errors_do_not_echo_the_input(self, api, seeded):
        response = await api.post("/auth/magic-link", json={"email": "<script>alert(1)</script>"})
        assert response.status_code == 400
        assert "<script>" not in response.text


class TestRateLimits:
    async def test_the_magic_link_limit_holds(self, api, seeded):
        codes = []
        for i in range(7):
            response = await api.post("/auth/magic-link", json={"email": f"user{i}@example.com"})
            codes.append(response.status_code)
        assert 429 in codes, "the per-IP magic-link limit must actually bite"
        limited = next(c for c in codes if c == 429)
        assert limited == 429

    async def test_a_429_carries_retry_after(self, api, seeded):
        last = None
        for i in range(8):
            last = await api.post("/auth/magic-link", json={"email": f"x{i}@example.com"})
            if last.status_code == 429:
                break
        assert last.status_code == 429
        assert int(last.headers["Retry-After"]) > 0
        assert last.json()["error"]["retry_after"] > 0

    async def test_the_per_email_limit_stops_mail_bombing_one_person(self, api, seeded):
        """One attacker across many IPs still must not be able to spam an inbox."""
        from overtake.core.ratelimit import LIMITS, subject_for_email
        from overtake.routes.deps import get_limiter

        limiter = get_limiter()
        subject = subject_for_email("victim@example.com")
        for _ in range(LIMITS["auth_magic_link_email"].count):
            await limiter.check(subject, LIMITS["auth_magic_link_email"])

        response = await api.post("/auth/magic-link", json={"email": "victim@example.com"})
        assert response.status_code == 429


class TestRateLimitIdentity:
    async def test_a_signed_in_visitor_is_limited_as_themselves(self, api, seeded):
        """Pages are rendered on the web app's server, so every visitor arrives from
        that one address. Keyed by address, they all shared a single allowance."""
        from overtake.models import RateLimitCounter

        await api.sign_in()
        assert (await api.get("/me")).status_code == 200

        async with api.sessionmaker() as session:
            subjects = (
                (
                    await session.execute(
                        select(RateLimitCounter.subject).where(RateLimitCounter.bucket == "me_read")
                    )
                )
                .scalars()
                .all()
            )
        assert subjects
        assert all(subject.startswith("user:") for subject in subjects)


@pytest.fixture
async def unvisited(ingest, stub, db):
    """FPL's reference data, but no league yet: the state a new visitor meets."""
    await ingest.ingest_bootstrap()
    await ingest.ingest_fixtures()
    await db.commit()
    return stub


class TestFirstVisit:
    """Pasting a league ID nobody has used before.

    This was a 404 for every one of them: the board read only leagues already in
    the database, and nothing ever put a new one there.
    """

    async def _finish_reading(self) -> None:
        import asyncio

        from overtake.services import first_view

        await asyncio.gather(*list(first_view._TASKS))

    async def test_the_first_visit_reads_the_league_and_asks_you_to_wait(
        self, api, unvisited, sessionmaker
    ):
        from overtake.models import League

        response = await api.get(f"/leagues/{unvisited.league_id}")
        assert response.status_code == 425
        assert "for the first time" in response.json()["error"]["message"]

        async with sessionmaker() as session:
            league = await session.get(League, unvisited.league_id)
        assert league is not None, "standings are read on the visit itself"
        assert league.name == "The Lads"

    async def test_the_board_appears_once_the_squads_are_read(self, api, unvisited):
        assert (await api.get(f"/leagues/{unvisited.league_id}")).status_code == 425
        await self._finish_reading()

        response = await api.get(f"/leagues/{unvisited.league_id}")
        assert response.status_code == 200
        body = response.json()
        assert len(body["rows"]) == 9
        assert all(0.0 <= row["p_win"] <= 1.0 for row in body["rows"])

    async def test_an_old_league_is_re_read_when_someone_opens_it(
        self, api, unvisited, sessionmaker
    ):
        """Opening a board is the signal that a league still matters to someone."""
        from datetime import UTC, datetime, timedelta

        from overtake.models import Job, League

        await api.get(f"/leagues/{unvisited.league_id}")
        await self._finish_reading()

        async with sessionmaker() as session:
            league = await session.get(League, unvisited.league_id)
            league.last_synced_at = datetime.now(UTC) - timedelta(days=7)
            await session.execute(delete(Job))
            await session.commit()

        assert (await api.get(f"/leagues/{unvisited.league_id}")).status_code == 200
        async with sessionmaker() as session:
            kinds = (await session.execute(select(Job.kind))).scalars().all()
        assert "ingest_league" in kinds, "a week-old league was served without a refresh"

    async def test_the_full_history_is_left_to_the_worker(self, api, unvisited, sessionmaker):
        """History and transfers take a minute; nobody should wait on them."""
        from overtake.models import Job

        await api.get(f"/leagues/{unvisited.league_id}")
        await self._finish_reading()

        async with sessionmaker() as session:
            kinds = (await session.execute(select(Job.kind))).scalars().all()
        assert "ingest_league" in kinds

    async def test_a_second_visit_while_reading_starts_no_second_read(
        self, api, unvisited, monkeypatch
    ):
        """The page and its metadata ask together, and people press refresh."""
        import asyncio

        from overtake.services import first_view

        # Hold the read open, so the second visit really does arrive mid-read.
        release = asyncio.Event()
        started: list[int] = []

        async def held_read(league_id: int) -> None:
            started.append(league_id)
            try:
                await release.wait()
            finally:
                first_view._READING.discard(league_id)

        monkeypatch.setattr(first_view, "_read_squads", held_read)
        assert (await api.get(f"/leagues/{unvisited.league_id}")).status_code == 425
        assert (await api.get(f"/leagues/{unvisited.league_id}")).status_code == 425
        assert started == [unvisited.league_id]

        release.set()
        await self._finish_reading()

    async def test_a_member_known_from_another_league_does_not_make_it_look_read(
        self, api, unvisited, ingest, db
    ):
        """The production bug, exactly.

        A manager sat in two leagues. The first league's read had stored his
        squad, so the second league asked "does any member have a squad?", got
        yes, and never fetched the other seven — the board showed him at 100%
        and everyone else at 0%.
        """
        from overtake.models import League, LeagueMember, Manager

        # His other league, already read: the state the new league meets.
        shared = unvisited.entry_ids[0]
        db.add(League(id=999001, name="His Other League", size=1, squads_read_at=None))
        db.add(Manager(entry_id=shared, player_name="Shared Manager"))
        await db.flush()
        db.add(LeagueMember(league_id=999001, entry_id=shared, rank=1, total=0))
        await db.flush()
        await ingest.ingest_manager_picks(shared, unvisited.current_gw)
        await db.commit()

        assert (await api.get(f"/leagues/{unvisited.league_id}")).status_code == 425
        await self._finish_reading()

        body = (await api.get(f"/leagues/{unvisited.league_id}")).json()
        wins = [row["p_win"] for row in body["rows"]]
        assert len(wins) == 9
        assert max(wins) < 0.99, "one manager certain to win means the rest were never read"
        assert sum(1 for w in wins if w > 0) > 1

    async def test_first_visits_are_rate_limited(self, api, unvisited, monkeypatch):
        """Each one costs an upstream request per member, so a scraper is capped."""
        from overtake.core import ratelimit

        monkeypatch.setitem(
            ratelimit.LIMITS,
            "league_first_view",
            ratelimit.Limit(1, ratelimit.HOUR, "league_first_view"),
        )
        assert (await api.get("/leagues/424242")).status_code == 404
        assert (await api.get("/leagues/424243")).status_code == 429


class TestSeasonMeta:
    async def test_the_fpl_manager_count_is_fpl_s_own(self, api, seeded, stub):
        """The homepage headline quotes it, so it must be FPL's number, not ours."""
        body = (await api.get("/meta/season")).json()
        assert body["fpl_managers"] == stub.bootstrap["total_players"]


class TestAskTheGaffer:
    """A follow-up question, answered from the simulation and nothing else."""

    async def _pro(self, api, league) -> None:
        await api.sign_in()
        await api.make_pro()
        await api.track(league.league_id)
        await api.set_entry_id(league.entry_ids[0])

    def _answering(self, monkeypatch, text: str = "Captain Wirtz to gain on Dan.") -> None:
        """Stand in for a working writer: the real one needs a key tests do not have."""
        from overtake.llm.brief import BriefGenerator, GenerationResult

        async def answer(self, payload, question):
            return GenerationResult(
                content={"answer": text, "cited_numbers": [], "refused": False},
                is_fallback=False,
                prompt_version="ask_gaffer.v1",
                model="test-model",
            )

        monkeypatch.setattr(BriefGenerator, "answer_question", answer)

    async def test_an_answer_costs_one_question(self, api, league, monkeypatch):
        await self._pro(api, league)
        self._answering(monkeypatch)
        before = (await api.get(f"/leagues/{league.league_id}/conversation")).json()

        response = await api.post(
            f"/leagues/{league.league_id}/ask", json={"message": "Who can I catch?"}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["answer"] == "Captain Wirtz to gain on Dan."
        assert body["remaining_today"] == before["remaining_today"] - 1

    async def test_a_question_the_writer_cannot_answer_costs_nothing(
        self, api, league, monkeypatch
    ):
        """It used to charge before answering, so a refusal still spent one."""
        from overtake.llm.brief import BriefGenerator, GenerationResult

        async def cannot_answer(self, payload, question):
            return GenerationResult(
                content={
                    "answer": "I could not answer that.",
                    "cited_numbers": [],
                    "refused": True,
                },
                is_fallback=True,
                prompt_version="ask_gaffer.v1",
                model="template",
                validation={"fallback_reason": "validation_numbers"},
            )

        monkeypatch.setattr(BriefGenerator, "answer_question", cannot_answer)
        await self._pro(api, league)
        before = (await api.get(f"/leagues/{league.league_id}/conversation")).json()

        response = await api.post(
            f"/leagues/{league.league_id}/ask", json={"message": "Who can I catch?"}
        )
        assert response.status_code == 200, response.text
        assert response.json()["is_fallback"] is True
        assert response.json()["remaining_today"] == before["remaining_today"]

    async def test_an_outage_says_unavailable_and_neither_charges_nor_stores(self, api, league):
        """The suite has no model configured: exactly what a dead key looks like.

        It used to answer "I could not answer that from the simulation without
        guessing" to every question, which blamed the question for an outage.
        """
        await self._pro(api, league)
        before = (await api.get(f"/leagues/{league.league_id}/conversation")).json()

        response = await api.post(
            f"/leagues/{league.league_id}/ask", json={"message": "Who can I catch?"}
        )
        assert response.status_code == 503, response.text
        error = response.json()["error"]
        assert error["code"] == "GAFFER_UNAVAILABLE"
        assert "unavailable right now" in error["message"]

        after = (await api.get(f"/leagues/{league.league_id}/conversation")).json()
        assert after["remaining_today"] == before["remaining_today"]
        assert after["messages"] == before["messages"], "an outage is not a reply"

    async def test_the_conversation_survives_a_reload(self, api, league, monkeypatch):
        await self._pro(api, league)
        self._answering(monkeypatch, "Hold your captain.")
        await api.post(f"/leagues/{league.league_id}/ask", json={"message": "Captain?"})

        history = (await api.get(f"/leagues/{league.league_id}/conversation")).json()
        assert history["messages"] == [
            {"role": "user", "content": "Captain?"},
            {"role": "assistant", "content": "Hold your captain."},
        ]
        assert history["allowed_today"] > 0

    async def test_the_day_s_allowance_is_enforced(self, api, league, monkeypatch):
        from dataclasses import replace

        from overtake.services import entitlements

        await self._pro(api, league)
        self._answering(monkeypatch)
        monkeypatch.setattr(
            entitlements, "PRO_LIMITS", replace(entitlements.PRO_LIMITS, gaffer_messages_per_day=1)
        )
        first = await api.post(f"/leagues/{league.league_id}/ask", json={"message": "One?"})
        assert first.status_code == 200, first.text
        second = await api.post(f"/leagues/{league.league_id}/ask", json={"message": "Two?"})
        assert second.status_code == 402

    async def test_a_free_account_cannot_ask_or_read(self, api, league):
        await api.sign_in()
        await api.track(league.league_id)
        ask = await api.post(f"/leagues/{league.league_id}/ask", json={"message": "Hi?"})
        history = await api.get(f"/leagues/{league.league_id}/conversation")
        assert ask.status_code == 402
        assert history.status_code == 402


class TestTrafficSources:
    """Which source brought a visitor, and whether that visit became anything."""

    async def _signups(self, sessionmaker) -> int:
        from sqlalchemy import func

        from overtake.models import AnalyticsEvent

        async with sessionmaker() as session:
            return (
                await session.execute(
                    select(func.count())
                    .select_from(AnalyticsEvent)
                    .where(AnalyticsEvent.name == "signup_completed")
                )
            ).scalar_one()

    async def test_a_first_sign_in_is_counted_as_a_signup_once(self, api, league, sessionmaker):
        """Nothing recorded sign-ups before, so paid conversion could never be computed."""
        await api.sign_in()
        assert await self._signups(sessionmaker) == 1
        await api.sign_in()
        assert await self._signups(sessionmaker) == 1, "signing in again is not signing up"

    async def test_a_signup_is_traced_back_to_its_source(self, api, league, sessionmaker):
        await api.post(
            "/analytics/event",
            json={"name": "visit_started", "props": {"source": "reddit.com", "medium": "social"}},
        )
        await api.post("/analytics/event", json={"name": "league_board_viewed", "props": {}})
        await api.sign_in()

        async with sessionmaker() as session:
            user = (await session.execute(select(User))).scalars().first()
            user.is_admin = True
            await session.commit()

        # This browser is the admin's, so the default view now hides it as our
        # own testing. The attribution itself is what this test is about.
        funnel = (await api.get("/analytics/funnel?include_internal=true")).json()
        reddit = next(row for row in funnel["by_source"] if row["source"] == "reddit.com")
        assert reddit["visitors"] == 1
        assert reddit["league_board_viewed"] == 1
        assert reddit["signup_completed"] == 1
        assert reddit["checkout_completed"] == 0
        assert funnel["funnel"]["signup_completed"] == 1

    async def test_our_own_testing_is_left_out_of_the_funnel(self, api, league, sessionmaker):
        """A quarter of every event recorded was the founder's own clicking.

        Counted, every rate on the scorecard reads high enough to look like a
        product that works.
        """
        await api.post(
            "/analytics/event",
            json={"name": "visit_started", "props": {"source": "reddit.com", "medium": "social"}},
        )
        await api.post("/analytics/event", json={"name": "league_board_viewed", "props": {}})
        await api.sign_in()
        async with sessionmaker() as session:
            user = (await session.execute(select(User))).scalars().first()
            user.is_admin = True
            await session.commit()

        funnel = (await api.get("/analytics/funnel")).json()
        assert funnel["funnel"]["league_board_viewed"] == 0, "our own visit counted as a user"
        assert funnel["by_source"] == []
        assert funnel["internal"]["hidden_events"] >= 2
        assert funnel["internal"]["browsers"] == 1

        everything = (await api.get("/analytics/funnel?include_internal=true")).json()
        assert everything["funnel"]["league_board_viewed"] == 1
        assert everything["internal"]["included"] is True

    async def test_a_browser_can_mark_itself_as_ours_without_signing_in(
        self, api, league, sessionmaker
    ):
        """Most testing is signed out — a phone, a private window, a shared link."""
        await api.post(
            "/analytics/event",
            json={"name": "league_board_viewed", "props": {"internal": True}},
        )
        await api.sign_in()
        async with sessionmaker() as session:
            user = (await session.execute(select(User))).scalars().first()
            user.is_admin = True
            await session.commit()

        funnel = (await api.get("/analytics/funnel")).json()
        assert funnel["funnel"]["league_board_viewed"] == 0
        assert funnel["internal"]["hidden_events"] >= 1


class TestErrorAlerts:
    """An error in production reaches a person, not only a log."""

    def _capture(self, monkeypatch) -> list[dict]:
        calls: list[dict] = []

        def fake_report(kind, *, where, error, error_id=None):
            calls.append({"kind": kind, "where": where, "error": error, "error_id": error_id})
            return True

        monkeypatch.setattr("overtake.services.ops_alerts.report", fake_report)
        return calls

    async def test_an_unhandled_api_error_is_reported(self, api, seeded, monkeypatch):
        calls = self._capture(monkeypatch)

        async def broken(_session):
            raise RuntimeError("the database vanished")

        monkeypatch.setattr("overtake.routes.players.get_current_gameweek", broken)
        # The test transport re-raises after the app's handler has answered; a
        # real server sends the handler's 500 and keeps going.
        with pytest.raises(RuntimeError):
            await api.get("/meta/season")
        [call] = calls
        assert call["where"] == "GET /api/v1/meta/season"
        assert call["error_id"], "the id the visitor is shown, so the alert can be matched to it"

    async def test_the_web_server_can_report_its_own_errors(self, api, seeded, monkeypatch):
        from overtake.core.config import settings
        from overtake.routes.deps import PROXY_SECRET_HEADER

        calls = self._capture(monkeypatch)
        monkeypatch.setattr(settings, "internal_proxy_secret", "s" * 48)
        response = await api.post(
            "/ops/report",
            csrf=False,
            headers={PROXY_SECRET_HEADER: "s" * 48},
            json={
                "path": "/app/brief?email=x",
                "kind": "render",
                "message": "boom",
                "digest": "d1",
            },
        )
        assert response.status_code == 202
        [call] = calls
        assert call["where"] == "/app/brief", "the query string can carry anything; it is dropped"
        assert call["error_id"] == "d1"

    @pytest.mark.parametrize("offered", [None, "a guess"])
    async def test_nobody_else_can_trigger_an_alert(self, api, seeded, monkeypatch, offered):
        from overtake.core.config import settings
        from overtake.routes.deps import PROXY_SECRET_HEADER

        calls = self._capture(monkeypatch)
        monkeypatch.setattr(settings, "internal_proxy_secret", "s" * 48)
        headers = {PROXY_SECRET_HEADER: offered} if offered else {}
        response = await api.post(
            "/ops/report", csrf=False, headers=headers, json={"message": "boom"}
        )
        assert response.status_code == 404
        assert calls == []

    async def test_a_background_job_that_gives_up_is_reported(self, db, monkeypatch):
        from overtake.models import Job
        from overtake.workers import jobs

        calls = self._capture(monkeypatch)

        async def always_fails(_session, _payload):
            raise RuntimeError("FPL is down")

        monkeypatch.setitem(jobs._HANDLERS, "doomed", always_fails)
        job = Job(kind="doomed", payload={}, attempts=jobs.MAX_ATTEMPTS - 1)
        db.add(job)
        await db.commit()
        await jobs.run_one(db, job)
        [call] = calls
        assert call["kind"] == "Background job gave up"
        assert call["where"] == "doomed"


# ---------------------------------------------------------------------------
# Regression tests for the October 2026 walkthrough findings
# ---------------------------------------------------------------------------


class TestBoardConsistency:
    """Odds, points and labels on one board come from one snapshot."""

    async def test_the_deadline_is_labelled_with_its_own_gameweek(self, api, league):
        """The recorded season sits between GW2 finishing and GW3's deadline: the
        dossier said "GW2" over GW3's countdown while the header said GW3."""
        you, rival = league.entry_ids[4], league.entry_ids[0]
        board = (await api.get(f"/leagues/{league.league_id}?entry={you}")).json()
        meta = (await api.get("/meta/season")).json()
        assert board["gameweek"] == league.current_gw
        assert board["deadline_gameweek"] == meta["next_gameweek"] == league.current_gw + 1
        dossier = (
            await api.get(f"/leagues/{league.league_id}/rivals/{rival}/dossier?you={you}")
        ).json()
        assert dossier["deadline_gameweek"] == meta["next_gameweek"]
        assert dossier["deadline_utc"] == board["deadline_utc"]

    async def test_every_run_is_identified_and_a_first_visit_run_is_provisional(
        self, api, league, sessionmaker
    ):
        from overtake.engine.profiling import ProfilingEngine
        from overtake.services.league_service import run_and_cache_simulation

        body = (await api.get(f"/leagues/{league.league_id}")).json()
        first = body["provenance"]
        assert first["run_id"]
        # Seeded without rival profiles: exactly a league's first visit.
        assert first["history_complete"] is False

        async with sessionmaker() as session:
            await ProfilingEngine(session).compute_and_store(league.entry_ids, league.current_gw)
            await run_and_cache_simulation(session, league.league_id, force=True)
            await session.commit()

        second = (await api.get(f"/leagues/{league.league_id}")).json()["provenance"]
        assert second["history_complete"] is True
        assert second["run_id"] != first["run_id"], "new inputs are a new, visible run"
        assert second["seed"] == first["seed"], "the seed alone could not tell them apart"

    async def test_odds_from_an_older_table_are_flagged_and_recomputed(
        self, api, league, sessionmaker
    ):
        from overtake.models import Job, LeagueMember

        body = (await api.get(f"/leagues/{league.league_id}")).json()
        assert body["freshness"]["odds_match_standings"] is True

        # A re-read lands new standings before the worker re-simulates.
        async with sessionmaker() as session:
            member = (
                (
                    await session.execute(
                        select(LeagueMember).where(LeagueMember.league_id == league.league_id)
                    )
                )
                .scalars()
                .first()
            )
            member.total = (member.total or 0) + 12
            await session.commit()

        body = (await api.get(f"/leagues/{league.league_id}")).json()
        assert body["freshness"]["odds_match_standings"] is False
        async with sessionmaker() as session:
            queued = (
                (
                    await session.execute(
                        select(Job).where(Job.dedupe_key == f"recompute:{league.league_id}")
                    )
                )
                .scalars()
                .all()
            )
        assert queued, "a board showing mismatched odds must queue the fix"

    async def test_needed_per_gameweek_follows_the_simulated_median(self, api, league):
        you = league.entry_ids[4]
        body = (await api.get(f"/leagues/{league.league_id}?entry={you}")).json()
        gameweeks_left = 38 - league.current_gw
        for row in body["rows"]:
            odds = row["odds_vs_you"]
            if odds is None:
                continue
            expected = round(max(0.0, -odds["gap_p50"]) / gameweeks_left, 2)
            assert odds["points_per_gw_needed"] == pytest.approx(expected, abs=0.011)

    async def test_the_headline_counts_rivals_above_by_points_and_odds_by_threshold(
        self, api, league
    ):
        from overtake.engine.simulator import CATCHABLE_THRESHOLD

        you = league.entry_ids[4]
        body = (await api.get(f"/leagues/{league.league_id}?entry={you}")).json()
        mine = next(r for r in body["rows"] if r["is_you"])
        above = [r for r in body["rows"] if r["manager"]["total"] > mine["manager"]["total"]]
        assert body["rivals_above"] == len(above)
        assert body["rivals_above_without_odds"] == 0
        assert body["catchable_count"] == sum(
            1 for r in above if r["odds_vs_you"]["p_above"] >= CATCHABLE_THRESHOLD
        )


class TestGameweekPageData:
    async def test_an_unplayed_gameweek_has_no_average_score(self, api, league):
        upcoming = (await api.get(f"/gameweeks/{league.current_gw + 2}")).json()
        assert upcoming["gameweek"]["is_finished"] is False
        assert upcoming["gameweek"]["average_score"] is None
        finished = (await api.get(f"/gameweeks/{league.current_gw}")).json()
        assert finished["gameweek"]["status"] == "finished"
        assert finished["gameweek"]["average_score"] is not None

    async def test_every_fixture_carries_an_explicit_status(self, api, league):
        body = (await api.get(f"/gameweeks/{league.current_gw}")).json()
        for fixture in body["fixtures"]:
            assert fixture["status"] in {"finished", "live", "upcoming", "unscheduled"}
            if fixture["status"] == "upcoming":
                assert fixture["score"] is None

    def test_status_rules(self):
        from datetime import UTC, datetime

        from overtake.models import Fixture, Gameweek
        from overtake.routes.players import fixture_status, gameweek_status

        now = datetime(2026, 10, 14, 12, tzinfo=UTC)

        def fixture(**kw):
            base = {
                "finished": False,
                "team_h_score": None,
                "team_a_score": None,
                "kickoff_utc": datetime(2026, 10, 18, 14, tzinfo=UTC),
            }
            base.update(kw)
            return Fixture(**base)

        assert fixture_status(fixture()) == "upcoming"
        assert fixture_status(fixture(kickoff_utc=None)) == "unscheduled"
        assert fixture_status(fixture(team_h_score=1, team_a_score=0)) == "live"
        assert fixture_status(fixture(team_h_score=2, team_a_score=1, finished=True)) == "finished"

        def gameweek(**kw):
            base = {"is_finished": False, "deadline_utc": datetime(2026, 10, 17, 10, tzinfo=UTC)}
            base.update(kw)
            return Gameweek(**base)

        assert gameweek_status(gameweek(), now) == "upcoming"
        passed = datetime(2026, 10, 10, tzinfo=UTC)
        assert gameweek_status(gameweek(deadline_utc=passed), now) == "in_progress"
        # A naive timestamp is UTC, not local time.
        naive = datetime(2026, 10, 14, 11)
        assert gameweek_status(gameweek(deadline_utc=naive), now) == "in_progress"
        assert gameweek_status(gameweek(is_finished=True), now) == "finished"


class TestPlayerComparisons:
    async def test_comparison_links_arrive_with_the_player(self, api, league, sessionmaker):
        from overtake.models import Player

        async with sessionmaker() as session:
            player = (
                (await session.execute(select(Player).order_by(Player.total_points.desc())))
                .scalars()
                .first()
            )
            peers = {
                p.slug
                for p in (
                    await session.execute(select(Player).where(Player.position == player.position))
                ).scalars()
            }

        body = (await api.get(f"/players/{player.slug}")).json()
        comparisons = body["comparisons"]
        assert comparisons, "the section must not depend on a second request"
        assert len(comparisons) <= 6
        for other in comparisons:
            assert other["slug"] != player.slug
            assert other["slug"] in peers, "same position only"
            assert abs(other["price"] - player.price_m) <= 3.0


class TestLeagueSizeLimit:
    """An expected product limit, not a failure."""

    def _resize(self, stub, size: int) -> None:
        import copy

        template = stub.league["standings"]["results"][0]
        results = []
        for i in range(size):
            row = copy.deepcopy(template)
            row.update({"id": 10_000 + i, "entry": 900_000 + i, "rank": i + 1, "rank_sort": i + 1})
            results.append(row)
        stub.league["standings"]["results"] = results
        stub.league["standings"]["has_next"] = False

    async def test_below_the_limit_is_read(self, api, unvisited):
        response = await api.get(f"/leagues/{unvisited.league_id}")
        assert response.status_code == 425

    async def test_exactly_at_the_limit_is_read(self, api, unvisited, monkeypatch):
        from overtake.services import first_view

        monkeypatch.setattr(first_view, "start_squad_read", lambda _league_id: True)
        self._resize(unvisited, 200)
        response = await api.get(f"/leagues/{unvisited.league_id}")
        assert response.status_code == 425

    async def test_above_the_limit_is_refused_as_a_limit(self, api, unvisited):
        self._resize(unvisited, 201)
        response = await api.get(f"/leagues/{unvisited.league_id}")
        assert response.status_code == 422
        error = response.json()["error"]
        assert error["code"] == "LEAGUE_TOO_LARGE"
        assert "200" in error["message"]


class TestViewerIdentity:
    """A link carries a viewpoint, not an identity."""

    async def test_a_signed_out_visitor_sees_the_viewpoint_they_picked(self, api, league):
        picked = league.entry_ids[2]
        body = (await api.get(f"/leagues/{league.league_id}?entry={picked}")).json()
        assert body["you"] == picked

    async def test_a_signed_in_member_is_themselves_whatever_the_link_says(self, api, league):
        mine, sharer = league.entry_ids[1], league.entry_ids[6]
        await api.sign_in()
        await api.set_entry_id(mine)
        body = (await api.get(f"/leagues/{league.league_id}?entry={sharer}")).json()
        assert body["you"] == mine
        assert [r["manager"]["entry_id"] for r in body["rows"] if r["is_you"]] == [mine]

    async def test_an_account_from_another_league_can_still_pick_a_viewpoint(self, api, league):
        picked = league.entry_ids[3]
        await api.sign_in()
        await api.set_entry_id(999_999_999)
        body = (await api.get(f"/leagues/{league.league_id}?entry={picked}")).json()
        assert body["you"] == picked

    async def test_the_dossier_follows_the_same_rule(self, api, league):
        mine, sharer, rival = league.entry_ids[1], league.entry_ids[6], league.entry_ids[0]
        await api.sign_in()
        await api.set_entry_id(mine)
        body = (
            await api.get(f"/leagues/{league.league_id}/rivals/{rival}/dossier?you={sharer}")
        ).json()
        assert body["you"]["entry_id"] == mine


class TestDemoBoard:
    """The board a visitor sees before they have a league ID of their own.

    It exists because 98% of people arriving from a search never typed one, and
    it is on a public, indexable page — so the one thing it must never do is
    carry a real manager's name, team or FPL entry id out of the database.
    """

    async def test_it_needs_no_league_id_and_no_account(self, api, league, monkeypatch):
        from overtake.core.config import settings

        monkeypatch.setattr(settings, "demo_league_id", league.league_id)
        response = await api.http.get(api.url("/leagues/demo"))

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["rows"], "the demo board came back empty"
        assert body["you"] is not None, "nobody is the viewer, so there is nothing to catch"

    async def test_no_real_identity_survives(self, api, league, monkeypatch, db):
        from sqlalchemy import select

        from overtake.core.config import settings
        from overtake.models import Manager

        monkeypatch.setattr(settings, "demo_league_id", league.league_id)
        raw = (await db.execute(select(Manager))).scalars().all()
        real_names = {m.player_name for m in raw} | {m.team_name for m in raw}

        response = await api.http.get(api.url("/leagues/demo"))
        text = response.text

        for name in real_names:
            assert name not in text, f"the demo board leaked {name!r}"
        assert str(league.league_id) not in text, "the demo board leaked the league id"

        body = response.json()
        served_ids = {row["manager"]["entry_id"] for row in body["rows"]}
        served_ids |= {
            row["odds_vs_you"]["entry_id"] for row in body["rows"] if row["odds_vs_you"] is not None
        }
        assert served_ids.isdisjoint(set(league.entry_ids)), "a real FPL entry id was served"
        assert body["league"]["name"] != "" and body["you"] in served_ids

    async def test_the_numbers_are_the_real_board_s_numbers(self, api, league, monkeypatch):
        """Anonymised, not invented: the arithmetic has to survive untouched."""
        from overtake.core.config import settings

        monkeypatch.setattr(settings, "demo_league_id", league.league_id)
        demo = (await api.http.get(api.url("/leagues/demo"))).json()

        viewer = league.entry_ids[len(league.entry_ids) // 2]
        real = (await api.get(f"/leagues/{league.league_id}?entry={viewer}")).json()

        assert [r["manager"]["total"] for r in demo["rows"]] == [
            r["manager"]["total"] for r in real["rows"]
        ]
        assert [round(r["p_win"], 6) for r in demo["rows"]] == [
            round(r["p_win"], 6) for r in real["rows"]
        ]
        assert demo["provenance"]["n_sims"] == real["provenance"]["n_sims"]

    async def test_the_head_to_head_odds_point_at_the_stand_ins(self, api, league, monkeypatch):
        """Each row's odds carry an entry id too; an un-remapped one leaks."""
        from overtake.core.config import settings

        monkeypatch.setattr(settings, "demo_league_id", league.league_id)
        body = (await api.http.get(api.url("/leagues/demo"))).json()

        ids = {row["manager"]["entry_id"] for row in body["rows"]}
        assert ids == set(range(1, len(body["rows"]) + 1))
        for row in body["rows"]:
            if row["odds_vs_you"] is not None:
                assert row["odds_vs_you"]["entry_id"] in ids

    async def test_switching_it_off_leaves_no_demo(self, api, league, monkeypatch):
        from overtake.core.config import settings

        monkeypatch.setattr(settings, "demo_league_id", 0)
        response = await api.http.get(api.url("/leagues/demo"))
        assert response.status_code == 404
