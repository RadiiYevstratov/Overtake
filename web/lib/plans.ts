/**
 * What the plans cost, in one place.
 *
 * The season pass is priced for the gameweeks still to be played, so the figure
 * cannot be written into the pages: in December a flat "€29.99 for the season"
 * would be quoting ten months for five. Every surface that names a price reads
 * it from here, and falls back to the list price only when the API cannot say.
 */

import { serverFetchPublic } from "@/lib/public-api";
import type { PlanPrices } from "@/lib/types";

/** The list prices, used only when the API cannot be reached. */
const LIST_MONTHLY = 4.99;
const LIST_SEASON = 29.99;

export type PlanCopy = {
  /** "€4.99" */
  monthly: string;
  /** What the season pass costs today: "€15.99" */
  season: string;
  /** Its full-season list price: "€29.99" */
  seasonFull: string;
  /** Whether today's price is below the list price. */
  prorated: boolean;
  gameweeksLeft: number;
  /** "August to May", or "the 21 gameweeks left" once the season is under way. */
  seasonCadence: string;
  /** One line for both plans, for paywalls and footnotes. */
  bothPlans: string;
};

function euros(amount: number): string {
  return `€${amount.toFixed(2)}`;
}

export function planCopyFrom(prices: PlanPrices | null): PlanCopy {
  const monthly = prices?.monthly?.amount ?? LIST_MONTHLY;
  const season = prices?.season?.amount ?? LIST_SEASON;
  const seasonFull = prices?.season?.full_amount ?? LIST_SEASON;
  const prorated = prices?.season?.prorated ?? false;
  const left = prices?.season?.gameweeks_left ?? 0;

  return {
    monthly: euros(monthly),
    season: euros(season),
    seasonFull: euros(seasonFull),
    prorated,
    gameweeksLeft: left,
    seasonCadence: prorated && left > 0 ? `the ${left} gameweeks left` : "August to May",
    bothPlans: prorated
      ? `${euros(monthly)} a month · ${euros(season)} for the rest of the season`
      : `${euros(monthly)} a month · ${euros(season)} for the season`,
  };
}

/**
 * What every price-bearing surface reads.
 *
 * Shared across visitors — the amount does not depend on who is asking — and
 * cached for five minutes. It only moves when a gameweek finishes, and a stale
 * copy quotes the *older, higher* price, so any drift is in the buyer's favour
 * rather than a charge they did not expect. A failure falls back to the list
 * price for the same reason: checkout refuses outright rather than charging it.
 */
export async function planCopy(): Promise<PlanCopy> {
  try {
    const prices = await serverFetchPublic<PlanPrices>("/billing/plans", { revalidate: 300 });
    return planCopyFrom(prices);
  } catch {
    return planCopyFrom(null);
  }
}
