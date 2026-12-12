import { planCopy } from "@/lib/plans";

/**
 * The one-line price footnote under a locked feature.
 *
 * Its own component because the season figure moves with the gameweeks left,
 * so it has to be read rather than written into whatever page shows it.
 */
export async function PlanPriceLine({ className }: { className?: string }) {
  const plans = await planCopy();
  return <p className={className}>{plans.bothPlans}</p>;
}
