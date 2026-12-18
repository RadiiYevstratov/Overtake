import { expect, test } from "@playwright/test";

import { planCopyFrom } from "@/lib/plans";
import type { PlanPrices } from "@/lib/types";

const prices = (season: Partial<NonNullable<PlanPrices["season"]>>): PlanPrices => ({
  monthly: { amount: 4.99, currency: "eur" },
  season: {
    amount: 29.99,
    full_amount: 29.99,
    currency: "eur",
    prorated: false,
    gameweeks_left: 38,
    gameweeks_total: 38,
    ...season,
  },
});

test.describe("what the pages are allowed to say a plan costs", () => {
  test("in August it is the full season at the full price", () => {
    const copy = planCopyFrom(prices({}));
    expect(copy.season).toBe("€29.99");
    expect(copy.seasonCadence).toBe("August to May");
    expect(copy.prorated).toBe(false);
    expect(copy.bothPlans).toBe("€4.99 a month · €29.99 for the season");
  });

  test("mid-season it names the price and the gameweeks it buys", () => {
    const copy = planCopyFrom(
      prices({ amount: 15.99, prorated: true, gameweeks_left: 21 }),
    );
    expect(copy.season).toBe("€15.99");
    expect(copy.seasonFull).toBe("€29.99");
    expect(copy.seasonCadence).toBe("the 21 gameweeks left");
    expect(copy.bothPlans).toBe("€4.99 a month · €15.99 for the rest of the season");
  });

  test("a price the API cannot state falls back to the list price, never to nothing", () => {
    const copy = planCopyFrom(null);
    expect(copy.monthly).toBe("€4.99");
    expect(copy.season).toBe("€29.99");
    expect(copy.prorated).toBe(false);
  });

  test("Stripe being down leaves the list price standing, not a blank", () => {
    const copy = planCopyFrom({ monthly: null, season: null });
    expect(copy.bothPlans).toBe("€4.99 a month · €29.99 for the season");
  });
});
