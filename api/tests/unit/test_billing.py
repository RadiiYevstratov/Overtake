"""Billing: the shapes Stripe actually sends, and the promises they keep.

Nothing here reaches Stripe. That is exactly why the pinned API version went
two years stale without a single test noticing — so the first test below closes
that gap by checking the pin against the installed SDK.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from overtake.models import User
from overtake.services.billing_service import (
    STRIPE_API_VERSION,
    BillingService,
    _period_end,
    prorate_cents,
)
from overtake.services.entitlements import Entitlements


def _ts(days: int) -> int:
    return int((datetime.now(UTC) + timedelta(days=days)).timestamp())


class TestApiVersion:
    def test_the_pin_matches_the_installed_sdk(self):
        """A stale pin is invisible until someone tries to pay.

        The pin sat at 2024-11-20.acacia while the SDK had moved on, and Stripe
        refused every live checkout: "Managed Payments is not supported on API
        version 2024-11-20.acacia". This fails in CI the moment an SDK upgrade
        moves past the pin, instead of at a customer's checkout.
        """
        from stripe._api_version import _ApiVersion

        assert STRIPE_API_VERSION == _ApiVersion.CURRENT, (
            "the pinned Stripe API version no longer matches the installed SDK; "
            "review the changes before bumping it"
        )


class TestPeriodEnd:
    """Stripe moved current_period_end from the subscription onto its items."""

    def test_it_reads_the_item_where_stripe_now_puts_it(self):
        assert _period_end({"items": {"data": [{"current_period_end": _ts(30)}]}}) is not None

    def test_it_still_reads_the_old_top_level_field(self):
        assert _period_end({"current_period_end": _ts(30)}) is not None

    def test_the_furthest_item_wins(self):
        obj = {
            "items": {
                "data": [
                    {"current_period_end": _ts(10)},
                    {"current_period_end": _ts(40)},
                ]
            }
        }
        end = _period_end(obj)
        assert end is not None and end > datetime.now(UTC) + timedelta(days=30)

    def test_absent_everywhere_is_none(self):
        assert _period_end({}) is None
        assert _period_end({"items": {"data": []}}) is None


class TestCancelledButPaidUp:
    async def test_access_lasts_until_the_period_ends(self, db, sessionmaker):
        """The pricing page promises access to the end of the period paid for.

        Reading the period end from the old location returned None, and the
        "cancelled but paid up" branch needs that date — so cancelling took
        access away immediately, which is precisely what the page says it will
        not do.
        """
        user = User(email="cancels@example.com", age_band="adult")
        db.add(user)
        await db.flush()

        await BillingService(db).handle_event(
            {
                "id": "evt_cancel_1",
                "type": "customer.subscription.updated",
                "data": {
                    "object": {
                        "id": "sub_cancel_1",
                        "customer": "cus_cancel_1",
                        "status": "canceled",
                        "cancel_at_period_end": True,
                        "metadata": {"user_id": str(user.id)},
                        "items": {"data": [{"current_period_end": _ts(12)}]},
                    }
                },
            }
        )
        await db.flush()

        entitlement = await Entitlements(db).for_user(user)
        assert entitlement.is_pro, "a cancelled but paid-up subscriber lost access early"
        assert entitlement.current_period_end is not None


class TestScheduledCancellation:
    """The Customer Portal cancels by scheduling `cancel_at`, not by the old flag.

    A real portal cancellation showed "Cancels Oct 12" in Stripe while our row
    said the subscription would renew, because only `cancel_at_period_end` was read.
    """

    @staticmethod
    async def _updated(db, user: User, event_id: str, **fields) -> None:
        await BillingService(db).handle_event(
            {
                "id": event_id,
                "type": "customer.subscription.updated",
                "data": {
                    "object": {
                        "id": "sub_portal",
                        "customer": "cus_portal",
                        "status": "active",
                        "metadata": {"user_id": str(user.id)},
                        "items": {"data": [{"current_period_end": _ts(27)}]},
                        **fields,
                    }
                },
            }
        )
        await db.flush()

    @staticmethod
    async def _user(db, email: str) -> User:
        user = User(email=email, age_band="adult")
        db.add(user)
        await db.flush()
        return user

    async def test_a_portal_cancellation_is_recorded_and_keeps_access(self, db):
        user = await self._user(db, "portal-cancel@example.com")
        await self._updated(db, user, "evt_portal_1", cancel_at_period_end=False, cancel_at=_ts(27))

        entitlement = await Entitlements(db).for_user(user)
        assert entitlement.cancel_at_period_end, "a scheduled cancellation must show as one"
        assert entitlement.is_pro, "access lasts until the date the customer paid through"

    async def test_undoing_the_cancellation_clears_it(self, db):
        user = await self._user(db, "portal-undo@example.com")
        await self._updated(db, user, "evt_portal_2", cancel_at_period_end=False, cancel_at=_ts(27))
        await self._updated(db, user, "evt_portal_3", cancel_at_period_end=False, cancel_at=None)

        entitlement = await Entitlements(db).for_user(user)
        assert not entitlement.cancel_at_period_end
        assert entitlement.is_pro

    async def test_a_date_before_the_period_end_ends_access_then(self, db):
        user = await self._user(db, "portal-early@example.com")
        await self._updated(db, user, "evt_portal_4", cancel_at=_ts(5))

        end = (await Entitlements(db).for_user(user)).current_period_end
        assert end is not None
        assert end < datetime.now(UTC) + timedelta(days=6), "access must stop at cancel_at"


def _signed_webhook(payload: dict) -> tuple[bytes, dict[str, str]]:
    """A webhook signed the way Stripe signs one.

    Posting it through the real route makes the real SDK build a real Event —
    the path every earlier test skipped by handing the service a plain dict.
    """
    import hashlib
    import hmac
    import json
    import time

    from overtake.core.config import settings

    body = json.dumps(payload).encode()
    stamp = int(time.time())
    digest = hmac.new(
        settings.stripe_webhook_secret.encode(), f"{stamp}.".encode() + body, hashlib.sha256
    ).hexdigest()
    headers = {"Stripe-Signature": f"t={stamp},v1={digest}", "Content-Type": "application/json"}
    return body, headers


class TestSignedWebhooksThroughTheSdk:
    """Real signatures and real SDK objects: the path production actually takes.

    Every billing test before these gave the service a plain dict, so none of
    them noticed that stripe-python 15 stopped making its objects dicts. The
    first real test payment returned 500 and left the buyer on the free plan.
    """

    async def test_a_season_pass_webhook_grants_pro(self, api, sessionmaker):
        async with sessionmaker() as session:
            user = User(email="season-buyer@example.com", age_band="adult")
            session.add(user)
            await session.commit()
            user_id = str(user.id)

        body, headers = _signed_webhook(
            {
                "id": "evt_signed_season",
                "object": "event",
                "type": "checkout.session.completed",
                "data": {
                    "object": {
                        "id": "cs_signed_season",
                        "object": "checkout.session",
                        "client_reference_id": user_id,
                        "customer": "cus_signed_season",
                        "mode": "payment",
                        "payment_status": "paid",
                        "metadata": {"plan": "season", "user_id": user_id},
                    }
                },
            }
        )
        response = await api.http.post(api.url("/webhooks/stripe"), content=body, headers=headers)
        assert response.status_code == 200, response.text

        async with sessionmaker() as session:
            refreshed = await session.get(User, user.id)
            assert (await Entitlements(session).for_user(refreshed)).is_pro

    async def test_a_monthly_checkout_reads_the_retrieved_subscription(
        self, api, sessionmaker, monkeypatch
    ):
        """The monthly path re-fetches the subscription from Stripe.

        What comes back is a real StripeObject, and the reads after it sat
        outside the try — so `.get()` raised and failed the webhook for every
        monthly buyer, even once the event itself was converted.
        """
        import stripe
        from sqlalchemy import select
        from stripe import StripeObject

        from overtake.models import Subscription

        async with sessionmaker() as session:
            user = User(email="monthly-buyer@example.com", age_band="adult")
            session.add(user)
            await session.commit()
            user_id = str(user.id)

        async def fake_retrieve(subscription_id, **_kwargs):
            return StripeObject.construct_from(
                {
                    "id": subscription_id,
                    "object": "subscription",
                    "customer": "cus_signed_monthly",
                    "status": "active",
                    "cancel_at_period_end": False,
                    "items": {
                        "object": "list",
                        "data": [{"object": "subscription_item", "current_period_end": _ts(30)}],
                    },
                },
                "sk_test_dummy",
            )

        monkeypatch.setattr(stripe.Subscription, "retrieve_async", fake_retrieve)

        body, headers = _signed_webhook(
            {
                "id": "evt_signed_monthly",
                "object": "event",
                "type": "checkout.session.completed",
                "data": {
                    "object": {
                        "id": "cs_signed_monthly",
                        "object": "checkout.session",
                        "client_reference_id": user_id,
                        "customer": "cus_signed_monthly",
                        "mode": "subscription",
                        "payment_status": "paid",
                        "subscription": "sub_signed_monthly",
                        "metadata": {"plan": "monthly", "user_id": user_id},
                    }
                },
            }
        )
        response = await api.http.post(api.url("/webhooks/stripe"), content=body, headers=headers)
        assert response.status_code == 200, response.text

        async with sessionmaker() as session:
            row = (
                await session.execute(select(Subscription).where(Subscription.user_id == user.id))
            ).scalar_one()
            assert row.status == "active"
            assert row.current_period_end is not None, "period end was not read from the items"
            refreshed = await session.get(User, user.id)
            assert (await Entitlements(session).for_user(refreshed)).is_pro


class TestPromotionCodes:
    """Where a discount code may be typed, and where it may not.

    The founder code is 100% off once: a free first month on the monthly plan,
    but applied to the one-time season pass it would give a whole season away.
    Stripe can restrict a coupon to a product, and this API version accepts that
    restriction and silently drops it — so the guard has to be here.
    """

    async def _checkout(self, sessionmaker, monkeypatch, plan: str) -> dict:
        import stripe
        from stripe import StripeObject

        from overtake.core.config import settings
        from overtake.models import User
        from overtake.services.billing_service import BillingService

        monkeypatch.setattr(settings, "stripe_secret_key", "sk_test_dummy")
        monkeypatch.setattr(settings, "stripe_price_monthly", "price_monthly")
        monkeypatch.setattr(settings, "stripe_price_season", "price_season")

        captured: dict = {}

        async def fake_create(**kwargs):
            captured.update(kwargs)
            return StripeObject.construct_from(
                {"id": "cs_test", "object": "checkout.session", "url": "https://stripe.test/c"},
                "sk_test_dummy",
            )

        async def fake_customer(**_kwargs):
            return StripeObject.construct_from(
                {"id": "cus_test", "object": "customer"}, "sk_test_dummy"
            )

        monkeypatch.setattr(stripe.checkout.Session, "create_async", fake_create)
        monkeypatch.setattr(stripe.Customer, "create_async", fake_customer)

        async with sessionmaker() as session:
            user = User(email=f"{plan}-promo@example.com", age_band="adult")
            session.add(user)
            await session.commit()
            await BillingService(session).create_checkout(user, plan)
        return captured

    async def test_the_monthly_plan_offers_a_code_box(self, sessionmaker, monkeypatch):
        captured = await self._checkout(sessionmaker, monkeypatch, "monthly")
        assert captured["allow_promotion_codes"] is True

    async def test_the_season_pass_does_not(self, sessionmaker, monkeypatch):
        captured = await self._checkout(sessionmaker, monkeypatch, "season")
        assert captured["allow_promotion_codes"] is False


class TestLaunchOffer:
    """What the homepage is allowed to promise about the founder code."""

    def _stub_codes(self, monkeypatch, rows: list[dict]) -> None:
        import stripe
        from stripe import StripeObject

        from overtake.core.config import settings
        from overtake.services import billing_service

        monkeypatch.setattr(settings, "stripe_secret_key", "sk_test_dummy")
        monkeypatch.setattr(settings, "stripe_price_monthly", "price_monthly")
        monkeypatch.setattr(settings, "founder_promo_code", "FOUNDER26")
        monkeypatch.setattr(billing_service, "_offer_cache", None)

        async def fake_list(**_kwargs):
            return StripeObject.construct_from({"object": "list", "data": rows}, "sk_test_dummy")

        monkeypatch.setattr(stripe.PromotionCode, "list_async", fake_list)

    async def test_it_reports_the_places_left(self, monkeypatch):
        from overtake.services.billing_service import founder_offer

        self._stub_codes(
            monkeypatch,
            [
                {
                    "object": "promotion_code",
                    "code": "FOUNDER26",
                    "max_redemptions": 30,
                    "times_redeemed": 7,
                }
            ],
        )
        offer = await founder_offer()
        assert (offer.active, offer.code, offer.remaining, offer.total) == (
            True,
            "FOUNDER26",
            23,
            30,
        )

    async def test_the_thirty_first_visitor_is_promised_nothing(self, monkeypatch):
        """A banner offering a code the checkout will refuse is worse than none."""
        from overtake.services.billing_service import founder_offer

        self._stub_codes(
            monkeypatch,
            [
                {
                    "object": "promotion_code",
                    "code": "FOUNDER26",
                    "max_redemptions": 30,
                    "times_redeemed": 30,
                }
            ],
        )
        offer = await founder_offer()
        assert offer.active is False
        assert offer.remaining == 0

    async def test_a_code_stripe_does_not_have_is_not_advertised(self, monkeypatch):
        from overtake.services.billing_service import founder_offer

        self._stub_codes(monkeypatch, [])
        assert (await founder_offer()).active is False

    async def test_stripe_being_down_hides_the_offer_rather_than_failing(self, monkeypatch):
        import stripe

        from overtake.services.billing_service import founder_offer

        self._stub_codes(monkeypatch, [])

        async def explode(**_kwargs):
            raise RuntimeError("stripe is down")

        monkeypatch.setattr(stripe.PromotionCode, "list_async", explode)
        assert (await founder_offer()).active is False


class TestSeasonPassPricing:
    """The season pass is sold for the gameweeks that are actually left.

    It expires on a fixed date, so a flat price quietly got worse every week:
    bought in December it bought five months of the ten it advertises. These
    tests pin the two halves of the fix — the arithmetic, and the promise that
    checkout never charges more than the page quoted.
    """

    def test_august_pays_the_full_price(self):
        assert prorate_cents(2999, 38, 38, 499) == 2999

    def test_december_pays_for_what_is_left(self):
        """21 of 38 gameweeks left -> 55% of the season, priced at EUR 15.99."""
        assert prorate_cents(2999, 21, 38, 499) == 1599

    def test_it_never_undercuts_a_single_month(self):
        """By April the proportional share is less than a month of Pro."""
        assert prorate_cents(2999, 2, 38, 499) == 499
        assert prorate_cents(2999, 0, 38, 499) == 499

    def test_the_rounding_never_goes_up(self):
        """Rounding is the buyer's, at every point in the season."""
        for left in range(0, 39):
            charged = prorate_cents(2999, left, 38, 0)
            assert charged <= 2999 * left // 38 or left == 38

    async def _gameweeks(self, sessionmaker, finished: int, total: int = 38) -> None:
        from overtake.core.config import settings
        from overtake.models import Gameweek

        async with sessionmaker() as session:
            for number in range(1, total + 1):
                session.add(
                    Gameweek(
                        id=number,
                        season=settings.season,
                        name=f"Gameweek {number}",
                        deadline_utc=datetime.now(UTC) + timedelta(days=number),
                        is_finished=number <= finished,
                    )
                )
            await session.commit()

    def _stub_prices(self, monkeypatch, *, season: int = 2999, monthly: int = 499) -> None:
        import stripe
        from stripe import StripeObject

        from overtake.core.config import settings
        from overtake.services import billing_service

        monkeypatch.setattr(settings, "stripe_secret_key", "sk_test_dummy")
        monkeypatch.setattr(settings, "stripe_price_monthly", "price_monthly")
        monkeypatch.setattr(settings, "stripe_price_season", "price_season")
        monkeypatch.setattr(billing_service, "_list_price_cache", None)

        amounts = {"price_monthly": monthly, "price_season": season}

        async def fake_retrieve(price_id, **_kwargs):
            return StripeObject.construct_from(
                {
                    "id": price_id,
                    "object": "price",
                    "unit_amount": amounts[price_id],
                    "currency": "eur",
                    "tax_behavior": "inclusive",
                    "product": "prod_pro",
                },
                "sk_test_dummy",
            )

        monkeypatch.setattr(stripe.Price, "retrieve_async", fake_retrieve)

    async def _checkout(self, sessionmaker, monkeypatch, email: str) -> dict:
        import stripe
        from stripe import StripeObject

        captured: dict = {}

        async def fake_create(**kwargs):
            captured.update(kwargs)
            return StripeObject.construct_from(
                {"id": "cs_test", "object": "checkout.session", "url": "https://stripe.test/c"},
                "sk_test_dummy",
            )

        async def fake_customer(**_kwargs):
            return StripeObject.construct_from(
                {"id": "cus_test", "object": "customer"}, "sk_test_dummy"
            )

        monkeypatch.setattr(stripe.checkout.Session, "create_async", fake_create)
        monkeypatch.setattr(stripe.Customer, "create_async", fake_customer)

        async with sessionmaker() as session:
            user = User(email=email, age_band="adult")
            session.add(user)
            await session.commit()
            await BillingService(session).create_checkout(user, "season")
        return captured

    async def test_the_price_page_quotes_the_pro_rated_amount(self, sessionmaker, monkeypatch):
        from overtake.services.billing_service import season_pass_price

        self._stub_prices(monkeypatch)
        await self._gameweeks(sessionmaker, finished=17)

        async with sessionmaker() as session:
            price = await season_pass_price(session)

        assert price is not None
        assert (price.gameweeks_left, price.gameweeks_total) == (21, 38)
        assert (price.amount_cents, price.full_amount_cents) == (1599, 2999)
        assert price.prorated is True

    async def test_mid_season_checkout_charges_the_pro_rated_amount(
        self, sessionmaker, monkeypatch
    ):
        self._stub_prices(monkeypatch)
        await self._gameweeks(sessionmaker, finished=17)

        captured = await self._checkout(sessionmaker, monkeypatch, "december@example.com")

        item = captured["line_items"][0]
        assert "price" not in item, "the stored full-season price was used mid-season"
        assert item["price_data"]["unit_amount"] == 1599
        assert item["price_data"]["product"] == "prod_pro"
        # Stripe Tax rejects price_data without this, and our prices include VAT.
        assert item["price_data"]["tax_behavior"] == "inclusive"

    async def test_a_whole_season_still_uses_the_stored_price(self, sessionmaker, monkeypatch):
        self._stub_prices(monkeypatch)
        await self._gameweeks(sessionmaker, finished=0)

        captured = await self._checkout(sessionmaker, monkeypatch, "august@example.com")

        assert captured["line_items"][0] == {"price": "price_season", "quantity": 1}

    async def test_it_refuses_rather_than_charging_the_full_price(self, sessionmaker, monkeypatch):
        """If the amount cannot be worked out, no sale beats a surprise sale."""
        import stripe

        from overtake.core.errors import ServiceUnavailable

        self._stub_prices(monkeypatch)
        await self._gameweeks(sessionmaker, finished=17)

        async def explode(*_args, **_kwargs):
            raise RuntimeError("stripe is down")

        monkeypatch.setattr(stripe.Price, "retrieve_async", explode)

        with pytest.raises(ServiceUnavailable):
            await self._checkout(sessionmaker, monkeypatch, "unpriceable@example.com")

    async def test_the_shape_the_pricing_page_reads(self, sessionmaker, monkeypatch):
        """The exact JSON `/billing/plans` serves; web/lib/types.ts mirrors it."""
        from overtake.services.billing_service import plan_prices

        self._stub_prices(monkeypatch)
        await self._gameweeks(sessionmaker, finished=17)

        async with sessionmaker() as session:
            body = await plan_prices(session)

        assert body == {
            "monthly": {"amount": 4.99, "currency": "eur"},
            "season": {
                "amount": 15.99,
                "full_amount": 29.99,
                "currency": "eur",
                "prorated": True,
                "gameweeks_left": 21,
                "gameweeks_total": 38,
            },
        }

    async def test_without_stripe_it_states_no_price_rather_than_a_guess(self, sessionmaker):
        from overtake.services.billing_service import plan_prices

        async with sessionmaker() as session:
            assert await plan_prices(session) == {"monthly": None, "season": None}

    async def test_with_no_gameweeks_ingested_it_sells_a_whole_season(
        self, sessionmaker, monkeypatch
    ):
        """Missing data must not invent a discount."""
        from overtake.services.billing_service import gameweeks_remaining

        async with sessionmaker() as session:
            assert await gameweeks_remaining(session) == (38, 38)
