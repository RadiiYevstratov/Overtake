"""Checkout and Customer Portal."""

from __future__ import annotations

from fastapi import APIRouter

from overtake.routes.deps import CurrentUser, DbSession, rate_limit
from overtake.routes.schemas import CheckoutOut, CheckoutRequest
from overtake.services.billing_service import BillingService, founder_offer, plan_prices

router = APIRouter(prefix="/billing", tags=["billing"])


@router.post("/checkout", response_model=CheckoutOut, dependencies=[rate_limit("billing")])
async def create_checkout(
    payload: CheckoutRequest, user: CurrentUser, db: DbSession
) -> CheckoutOut:
    """Start Stripe Checkout. The price comes from config, never from the client."""
    session = await BillingService(db).create_checkout(user, payload.plan)
    return CheckoutOut(url=session.url)


@router.post("/portal", response_model=CheckoutOut, dependencies=[rate_limit("billing")])
async def create_portal(user: CurrentUser, db: DbSession) -> CheckoutOut:
    """Open the Customer Portal: upgrade, downgrade, card, and one-click cancel."""
    return CheckoutOut(url=await BillingService(db).create_portal_link(user))


@router.get("/plans", dependencies=[rate_limit("player_read")])
async def plans(db: DbSession) -> dict:
    """What each plan costs today. Public: the pricing page and paywall show it.

    The season pass is scaled to the gameweeks still to be played, so this is
    read rather than written into the page — a quoted price that checkout would
    not honour is worse than no price.
    """
    return await plan_prices(db)


@router.get("/offer", dependencies=[rate_limit("player_read")])
async def launch_offer() -> dict:
    """The launch code and how many places are left. Public: the homepage shows it."""
    offer = await founder_offer()
    return {
        "active": offer.active,
        "code": offer.code,
        "remaining": offer.remaining,
        "total": offer.total,
    }
