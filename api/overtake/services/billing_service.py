"""Stripe billing.

Two rules hold this together:

*   **Stripe is the source of truth.** The `subscriptions` table is a mirror.
    On any ambiguity we re-fetch rather than trust our own row.
*   **The backend decides entitlement.** Frontend plan state is a rendering
    hint, never a gate, and no client-supplied plan or price ever reaches
    Stripe — the price id comes from config.

The season pass is a one-time payment granting access until a stored date, not
a ten-month subscription. That avoids a surprise auto-charge, which matters for
a young audience, and it also sidesteps Stripe Billing's 0.7% recurring fee.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from overtake.core.config import settings
from overtake.core.errors import Conflict, PaymentRequired, ServiceUnavailable, ValidationError
from overtake.core.logging import get_logger
from overtake.models import Gameweek, StripeEvent, Subscription, User

log = get_logger(__name__)

HANDLED_EVENTS = frozenset(
    {
        "checkout.session.completed",
        "customer.subscription.created",
        "customer.subscription.updated",
        "customer.subscription.deleted",
        "invoice.paid",
        "invoice.payment_failed",
    }
)

LIVE_STATUSES = frozenset({"active", "trialing"})


@dataclass
class CheckoutSession:
    url: str
    session_id: str


# Pinned, so an SDK upgrade cannot silently change the shape of what we parse.
# Two constraints bind it: Managed Payments is rejected outright on anything
# older than 2025-03-31.basil, and it has to match what the installed SDK is
# typed against. A test asserts those agree, so an SDK bump fails in CI rather
# than at a customer's checkout — which is how the stale pin was found.
STRIPE_API_VERSION = "2026-08-26.dahlia"


def _stripe() -> Any:
    import stripe

    stripe.api_key = settings.stripe_secret_key
    stripe.api_version = STRIPE_API_VERSION
    return stripe


@dataclass(frozen=True)
class FounderOffer:
    """The launch code, as Stripe currently has it."""

    active: bool
    code: str = ""
    remaining: int | None = None
    total: int | None = None


_offer_cache: tuple[float, FounderOffer] | None = None
OFFER_CACHE_SECONDS = 600


async def founder_offer() -> FounderOffer:
    """How many free months are left, straight from Stripe.

    The homepage advertises the code, so the count has to be the real one: a
    banner still promising a free month after the thirtieth person took it is
    a promise the checkout will refuse, so it is read from Stripe rather than
    written into the page. Ten minutes of cache: the count moves thirty times
    in total, and asking more often costs more in woken database and Stripe
    calls than the staleness is worth.
    """
    global _offer_cache
    now = time.monotonic()
    if _offer_cache is not None and now - _offer_cache[0] < OFFER_CACHE_SECONDS:
        return _offer_cache[1]

    offer = FounderOffer(active=False)
    code = settings.founder_promo_code.strip()
    if code and settings.stripe_configured:
        try:
            stripe = _stripe()
            found = await stripe.PromotionCode.list_async(code=code, active=True, limit=1)
            rows = [row.to_dict() for row in found.data]
            if rows:
                row = rows[0]
                total = row.get("max_redemptions")
                used = row.get("times_redeemed") or 0
                remaining = None if total is None else max(0, total - used)
                offer = FounderOffer(
                    active=remaining is None or remaining > 0,
                    code=row.get("code", code),
                    remaining=remaining,
                    total=total,
                )
        except Exception as exc:
            # A banner is not worth an error page; the offer simply does not show.
            log.warning("billing.offer_unavailable", error=type(exc).__name__)

    _offer_cache = (now, offer)
    return offer


# ---------------- what a plan costs today ----------------

SEASON_GAMEWEEKS = 38


@dataclass(frozen=True)
class ListPrice:
    """A plan's list price, exactly as Stripe holds it."""

    amount_cents: int
    currency: str
    tax_behavior: str
    product: str

    @property
    def amount(self) -> float:
        return self.amount_cents / 100


@dataclass(frozen=True)
class SeasonPassPrice:
    """What the season pass costs right now, and why.

    The pass always ends on a fixed date (`season_ends_at`), so one flat price
    made it worse value every week: bought in December it buys five months, not
    ten, for the same money. The amount is therefore scaled by the gameweeks
    still to be played, and the full price comes back in August on its own.
    """

    amount_cents: int
    currency: str
    full_amount_cents: int
    tax_behavior: str
    product: str
    gameweeks_left: int
    gameweeks_total: int

    @property
    def prorated(self) -> bool:
        return self.amount_cents < self.full_amount_cents

    @property
    def amount(self) -> float:
        return self.amount_cents / 100

    @property
    def full_amount(self) -> float:
        return self.full_amount_cents / 100


_list_price_cache: tuple[float, dict[str, ListPrice]] | None = None
LIST_PRICE_CACHE_SECONDS = 600


async def _list_prices() -> dict[str, ListPrice]:
    """The monthly and season list prices, read from Stripe.

    Read rather than written into config, so the number on the pricing page
    cannot disagree with what checkout charges. Cached: it changes once a
    season at most.
    """
    global _list_price_cache
    now = time.monotonic()
    if _list_price_cache is not None and now - _list_price_cache[0] < LIST_PRICE_CACHE_SECONDS:
        return _list_price_cache[1]

    stripe = _stripe()
    prices: dict[str, ListPrice] = {}
    for plan, price_id in (
        ("monthly", settings.stripe_price_monthly),
        ("season", settings.stripe_price_season),
    ):
        if not price_id:
            continue
        row = (await stripe.Price.retrieve_async(price_id)).to_dict()
        amount = row.get("unit_amount")
        if amount is None:
            continue
        behaviour = str(row.get("tax_behavior") or "")
        prices[plan] = ListPrice(
            amount_cents=int(amount),
            currency=str(row.get("currency") or "eur"),
            # Checkout rejects `price_data` without this while Stripe Tax is
            # on, and Stripe reports "unspecified" for a price that predates
            # the field. Our prices include VAT, as the pricing page says.
            tax_behavior=behaviour if behaviour in ("inclusive", "exclusive") else "inclusive",
            product=str(row.get("product") or ""),
        )

    _list_price_cache = (now, prices)
    return prices


async def gameweeks_remaining(session: AsyncSession) -> tuple[int, int]:
    """Gameweeks still to be played this season, and how many there are."""
    row = (
        await session.execute(
            select(
                func.count(Gameweek.id),
                func.count(Gameweek.id).filter(Gameweek.is_finished.is_(False)),
            ).where(Gameweek.season == settings.season)
        )
    ).one()
    total = int(row[0] or 0)
    if not total:
        # Nothing ingested yet. Price it as a whole season rather than invent a
        # discount from missing data.
        return SEASON_GAMEWEEKS, SEASON_GAMEWEEKS
    return int(row[1] or 0), total


def prorate_cents(full_cents: int, left: int, total: int, floor_cents: int) -> int:
    """Scale a full-season price to the gameweeks that are left.

    Rounds down to the euro and lands on .99, so a pro-rated price reads as a
    price and not as a rounding error, and never rounds up against the buyer.
    The floor stops the pass from undercutting a single month of Pro, which it
    would otherwise do every April.
    """
    if total <= 0 or left >= total:
        return full_cents
    share = full_cents * max(0, left) // total
    whole = share // 100 * 100
    nice = whole - 1 if whole >= 100 else share
    return max(min(floor_cents, full_cents), min(full_cents, nice))


async def season_pass_price(session: AsyncSession) -> SeasonPassPrice | None:
    """The season pass as it should be sold today, or None if Stripe cannot say."""
    if not settings.stripe_configured:
        return None
    try:
        prices = await _list_prices()
    except Exception as exc:
        # The caller decides what to do: the pricing page hides a price it
        # cannot vouch for, checkout refuses rather than overcharge.
        log.warning("billing.list_price_unavailable", error=type(exc).__name__)
        return None
    season = prices.get("season")
    if season is None:
        return None
    left, total = await gameweeks_remaining(session)
    monthly = prices.get("monthly")
    floor = monthly.amount_cents if monthly else season.amount_cents
    return SeasonPassPrice(
        amount_cents=prorate_cents(season.amount_cents, left, total, floor),
        currency=season.currency,
        full_amount_cents=season.amount_cents,
        tax_behavior=season.tax_behavior,
        product=season.product,
        gameweeks_left=left,
        gameweeks_total=total,
    )


async def plan_prices(session: AsyncSession) -> dict[str, Any]:
    """Both plans as they stand today, for the pricing page and the paywall."""
    try:
        prices = await _list_prices() if settings.stripe_configured else {}
    except Exception as exc:
        log.warning("billing.list_price_unavailable", error=type(exc).__name__)
        prices = {}
    monthly = prices.get("monthly")
    season = await season_pass_price(session)
    return {
        "monthly": None
        if monthly is None
        else {
            "amount": monthly.amount,
            "currency": monthly.currency,
        },
        "season": None
        if season is None
        else {
            "amount": season.amount,
            "full_amount": season.full_amount,
            "currency": season.currency,
            "prorated": season.prorated,
            "gameweeks_left": season.gameweeks_left,
            "gameweeks_total": season.gameweeks_total,
        },
    }


def _period_end(obj: Any) -> datetime | None:
    """When the current period ends, whichever shape Stripe sends.

    `current_period_end` was removed from the Subscription object and now sits
    on each subscription item. Reading only the old place yields None on every
    current API version, and a None here is not loud: an active subscriber is
    unaffected, but a cancelled-but-paid-up one loses access the moment they
    cancel instead of at the end of the period they paid for.
    """
    direct = _to_datetime(obj.get("current_period_end"))
    if direct is not None:
        return direct
    container = obj.get("items") or {}
    rows = container.get("data") if hasattr(container, "get") else None
    ends = [_to_datetime((row or {}).get("current_period_end")) for row in rows or []]
    live = [end for end in ends if end is not None]
    # Several items can carry different periods; the entitlement lasts until the
    # last one the customer has paid through.
    return max(live) if live else None


def _to_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromtimestamp(int(value), tz=UTC)
    except (TypeError, ValueError, OSError):
        return None


def _cancellation(obj: Any) -> tuple[bool, datetime | None]:
    """Whether the subscription is set to end, and when access actually stops.

    Stripe says "this ends" in two ways: the `cancel_at_period_end` flag, and a
    scheduled `cancel_at` date. The Customer Portal now uses the second —
    cancelling there leaves the flag false and sets `cancel_at` to the end of
    the paid period — so reading only the flag recorded a cancelled subscriber
    as renewing: no "Pro until" notice, and a row that disagreed with Stripe.
    A `cancel_at` before the period end brings the end of access forward too.
    """
    access_until = _period_end(obj)
    cancel_at = _to_datetime(obj.get("cancel_at"))
    ending = bool(obj.get("cancel_at_period_end")) or cancel_at is not None
    if cancel_at is not None and (access_until is None or cancel_at < access_until):
        access_until = cancel_at
    return ending, access_until


class BillingService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ---------------- checkout ----------------

    async def create_checkout(self, user: User, plan: str) -> CheckoutSession:
        if not settings.stripe_configured:
            raise ServiceUnavailable("Payments are not configured yet.")
        if plan not in ("monthly", "season"):
            raise ValidationError("Choose either the monthly plan or the season pass.")
        if not user.can_purchase:
            # Under-16s are deliberately not sold to (11-legal-security-risk.md).
            raise PaymentRequired(
                "Overtake Pro is not available to under-16s. Everything on the free "
                "plan stays available to you.",
                code="AGE_RESTRICTED",
            )

        from overtake.services.entitlements import Entitlements

        entitlement = await Entitlements(self.session).for_user(user)
        if entitlement.is_pro:
            raise Conflict("You already have Overtake Pro.", code="ALREADY_SUBSCRIBED")

        stripe = _stripe()
        customer_id = await self._ensure_customer(user)
        price_id = (
            settings.stripe_price_monthly if plan == "monthly" else settings.stripe_price_season
        )
        line_item: dict[str, Any] = {"price": price_id, "quantity": 1}
        if plan == "season":
            line_item = await self._season_line_item(price_id)
        base = settings.web_base_url.rstrip("/")

        try:
            session = await stripe.checkout.Session.create_async(
                mode="subscription" if plan == "monthly" else "payment",
                customer=customer_id,
                # Ties the webhook back to a user even if the customer record drifts.
                client_reference_id=str(user.id),
                line_items=[line_item],
                # Stripe Tax handles EU VAT OSS and UK VAT calculation; filing
                # remains the founder's obligation.
                automatic_tax={"enabled": True},
                customer_update={"address": "auto", "name": "auto"},
                tax_id_collection={"enabled": True},
                # The monthly plan only. The founder code is a free first month,
                # and a 100%-off coupon applied to the one-time season pass would
                # give a whole season away. Stripe can restrict a coupon to a
                # product, but this API version accepts `applies_to` and silently
                # ignores it, so the guard lives here: the season pass simply
                # offers nowhere to type a code.
                allow_promotion_codes=(plan == "monthly"),
                # Land back on whatever they were blocked on, unlocked.
                success_url=f"{base}/app/welcome?session_id={{CHECKOUT_SESSION_ID}}",
                cancel_url=f"{base}/pricing?cancelled=1",
                metadata={"user_id": str(user.id), "plan": plan},
                **(
                    {"subscription_data": {"metadata": {"user_id": str(user.id), "plan": plan}}}
                    if plan == "monthly"
                    else {
                        "payment_intent_data": {"metadata": {"user_id": str(user.id), "plan": plan}}
                    }
                ),
            )
        except Exception as exc:
            log.error("billing.checkout_failed", error=type(exc).__name__)
            raise ServiceUnavailable("We could not start checkout. Please try again.") from exc

        log.info("billing.checkout_created", user_id=str(user.id), plan=plan)
        return CheckoutSession(url=session.url, session_id=session.id)

    async def _season_line_item(self, price_id: str) -> dict[str, Any]:
        """The season pass priced for the gameweeks that are actually left.

        Mid-season the amount no longer matches the stored price, so it goes to
        Stripe as `price_data` against the same product. If the amount cannot be
        worked out, checkout refuses: charging the list price for half a season
        after the page quoted a pro-rated one would be the one thing this
        codebase promises never to do.
        """
        price = await season_pass_price(self.session)
        if price is None:
            left, total = await gameweeks_remaining(self.session)
            if left >= total:
                return {"price": price_id, "quantity": 1}
            raise ServiceUnavailable("We could not price the season pass just now.")
        if not price.prorated or not price.product:
            return {"price": price_id, "quantity": 1}
        return {
            "quantity": 1,
            "price_data": {
                "currency": price.currency,
                "product": price.product,
                "unit_amount": price.amount_cents,
                "tax_behavior": price.tax_behavior,
            },
        }

    async def create_portal_link(self, user: User) -> str:
        """The Customer Portal handles upgrade, downgrade, card and cancellation.

        We build no billing UI, which means no dark patterns are possible in it.
        """
        if not settings.stripe_configured:
            raise ServiceUnavailable("Payments are not configured yet.")
        subscription = await self._latest_subscription(user)
        customer_id = subscription.stripe_customer_id if subscription else None
        if not customer_id:
            raise Conflict("You do not have a billing account yet.", code="NO_CUSTOMER")

        stripe = _stripe()
        try:
            portal = await stripe.billing_portal.Session.create_async(
                customer=customer_id,
                return_url=f"{settings.web_base_url.rstrip('/')}/app/account",
            )
        except Exception as exc:
            log.error("billing.portal_failed", error=type(exc).__name__)
            raise ServiceUnavailable("We could not open the billing portal.") from exc
        return portal.url

    async def _ensure_customer(self, user: User) -> str:
        existing = await self._latest_subscription(user)
        if existing and existing.stripe_customer_id:
            return existing.stripe_customer_id
        stripe = _stripe()
        customer = await stripe.Customer.create_async(
            email=user.email, metadata={"user_id": str(user.id)}
        )
        return customer.id

    async def _latest_subscription(self, user: User) -> Subscription | None:
        return (
            (
                await self.session.execute(
                    select(Subscription)
                    .where(Subscription.user_id == user.id)
                    .order_by(Subscription.updated_at.desc())
                )
            )
            .scalars()
            .first()
        )

    # ---------------- webhooks ----------------

    def verify_signature(self, payload: bytes, signature: str | None) -> dict[str, Any]:
        """Verify and parse. An unverified webhook is discarded, never processed."""
        if not settings.stripe_webhook_secret:
            raise ServiceUnavailable("Webhooks are not configured.")
        stripe = _stripe()
        try:
            event = stripe.Webhook.construct_event(
                payload, signature or "", settings.stripe_webhook_secret
            )
        except Exception as exc:
            log.warning("billing.bad_signature", error=type(exc).__name__)
            raise ValidationError("Invalid webhook signature.", code="BAD_SIGNATURE") from exc
        # A plain dict, not the SDK object. From stripe-python 15 a StripeObject
        # is no longer a dict: `dict(event)` raises and `.get()` does not exist,
        # while every handler below is written against plain mappings.
        return event.to_dict()

    async def already_processed(self, event_id: str) -> bool:
        return (await self.session.get(StripeEvent, event_id)) is not None

    async def handle_event(self, event: dict[str, Any]) -> str:
        """Process one webhook, idempotently and inside the caller's transaction."""
        event_id = str(event.get("id") or "")
        event_type = str(event.get("type") or "")
        if not event_id:
            raise ValidationError("Webhook is missing an event id.")

        if await self.already_processed(event_id):
            log.info("billing.event_replayed", event_type=event_type)
            return "duplicate"

        self.session.add(StripeEvent(id=event_id, type=event_type))

        if event_type not in HANDLED_EVENTS:
            return "ignored"

        obj = (event.get("data") or {}).get("object") or {}
        handler = {
            "checkout.session.completed": self._on_checkout_completed,
            "customer.subscription.created": self._on_subscription_change,
            "customer.subscription.updated": self._on_subscription_change,
            "customer.subscription.deleted": self._on_subscription_deleted,
            "invoice.paid": self._on_invoice_paid,
            "invoice.payment_failed": self._on_invoice_failed,
        }[event_type]
        await handler(obj)
        log.info("billing.event_processed", event_type=event_type)
        return "processed"

    async def _resolve_user(self, obj: dict[str, Any]) -> User | None:
        """Find the user from client_reference_id, metadata, or the customer id."""
        metadata = obj.get("metadata") or {}
        user_id = obj.get("client_reference_id") or metadata.get("user_id")
        if user_id:
            import uuid

            try:
                user = await self.session.get(User, uuid.UUID(str(user_id)))
            except (ValueError, AttributeError):
                user = None
            if user is not None:
                return user

        customer_id = obj.get("customer")
        if customer_id:
            subscription = (
                (
                    await self.session.execute(
                        select(Subscription).where(
                            Subscription.stripe_customer_id == str(customer_id)
                        )
                    )
                )
                .scalars()
                .first()
            )
            if subscription is not None:
                return await self.session.get(User, subscription.user_id)
        log.warning("billing.user_unresolved", keys=sorted(obj.keys())[:8])
        return None

    async def _on_checkout_completed(self, obj: dict[str, Any]) -> None:
        user = await self._resolve_user(obj)
        if user is None:
            return
        plan = (obj.get("metadata") or {}).get("plan", "monthly")
        customer_id = str(obj.get("customer") or "")

        if plan == "season" or obj.get("mode") == "payment":
            # A one-time payment granting entitlement to a stored date.
            if obj.get("payment_status") not in ("paid", "no_payment_required"):
                log.warning("billing.season_pass_unpaid", user_id=str(user.id))
                return
            user.season_pass_ends_at = _season_end()
            await self._upsert_subscription(
                user,
                customer_id=customer_id,
                subscription_id=None,
                plan="season",
                status="active",
                period_end=user.season_pass_ends_at,
                cancel_at_period_end=False,
            )
            log.info("billing.season_pass_granted", user_id=str(user.id))
            return

        subscription_id = obj.get("subscription")
        if subscription_id:
            await self._sync_subscription_from_stripe(user, str(subscription_id), customer_id)

    async def _on_subscription_change(self, obj: dict[str, Any]) -> None:
        user = await self._resolve_user(obj)
        if user is None:
            return
        ending, access_until = _cancellation(obj)
        await self._upsert_subscription(
            user,
            customer_id=str(obj.get("customer") or ""),
            subscription_id=str(obj.get("id") or ""),
            plan="monthly",
            status=str(obj.get("status") or "incomplete"),
            period_end=access_until,
            cancel_at_period_end=ending,
        )

    async def _on_subscription_deleted(self, obj: dict[str, Any]) -> None:
        user = await self._resolve_user(obj)
        if user is None:
            return
        await self._upsert_subscription(
            user,
            customer_id=str(obj.get("customer") or ""),
            subscription_id=str(obj.get("id") or ""),
            plan="monthly",
            status="canceled",
            period_end=_period_end(obj),
            cancel_at_period_end=False,
        )
        log.info("billing.subscription_cancelled", user_id=str(user.id))

    async def _on_invoice_paid(self, obj: dict[str, Any]) -> None:
        user = await self._resolve_user(obj)
        subscription_id = obj.get("subscription")
        if user is None or not subscription_id:
            return
        await self._sync_subscription_from_stripe(
            user, str(subscription_id), str(obj.get("customer") or "")
        )

    async def _on_invoice_failed(self, obj: dict[str, Any]) -> None:
        """A failed payment starts a grace period. It never deletes data."""
        user = await self._resolve_user(obj)
        if user is None:
            return
        subscription = await self._latest_subscription(user)
        if subscription is not None:
            subscription.status = "past_due"
            subscription.updated_at = datetime.now(UTC)
        log.info("billing.payment_failed", user_id=str(user.id))

    async def _sync_subscription_from_stripe(
        self, user: User, subscription_id: str, customer_id: str
    ) -> None:
        """Re-fetch from Stripe rather than trusting the webhook body."""
        stripe = _stripe()
        try:
            remote = await stripe.Subscription.retrieve_async(subscription_id)
        except Exception as exc:
            log.error("billing.sync_failed", error=type(exc).__name__)
            return
        # Convert before reading. A StripeObject has no .get() in stripe-python
        # 15, and these reads sit outside the try above, so the AttributeError
        # escaped and failed the whole webhook — for every monthly checkout.
        remote = remote.to_dict()
        ending, access_until = _cancellation(remote)
        await self._upsert_subscription(
            user,
            customer_id=customer_id or str(remote.get("customer") or ""),
            subscription_id=subscription_id,
            plan="monthly",
            status=str(remote.get("status") or "incomplete"),
            period_end=access_until,
            cancel_at_period_end=ending,
        )

    async def _upsert_subscription(
        self,
        user: User,
        *,
        customer_id: str,
        subscription_id: str | None,
        plan: str,
        status: str,
        period_end: datetime | None,
        cancel_at_period_end: bool,
    ) -> Subscription:
        existing = None
        if subscription_id:
            existing = (
                (
                    await self.session.execute(
                        select(Subscription).where(
                            Subscription.stripe_subscription_id == subscription_id
                        )
                    )
                )
                .scalars()
                .first()
            )
        if existing is None:
            existing = await self._latest_subscription(user)

        now = datetime.now(UTC)
        if existing is None:
            existing = Subscription(
                user_id=user.id,
                stripe_customer_id=customer_id,
                stripe_subscription_id=subscription_id,
                plan=plan,
                status=status,
                current_period_end=period_end,
                cancel_at_period_end=cancel_at_period_end,
                created_at=now,
                updated_at=now,
            )
            self.session.add(existing)
        else:
            existing.stripe_customer_id = customer_id or existing.stripe_customer_id
            if subscription_id:
                existing.stripe_subscription_id = subscription_id
            existing.plan = plan
            existing.status = status
            existing.current_period_end = period_end
            existing.cancel_at_period_end = cancel_at_period_end
            existing.updated_at = now
        await self.session.flush()
        return existing


def _season_end() -> datetime:
    """When a season pass expires. Configured, because the season moves."""
    try:
        return datetime.fromisoformat(settings.season_ends_at.replace("Z", "+00:00"))
    except ValueError:
        return datetime(2027, 5, 31, 23, 59, 59, tzinfo=UTC)
