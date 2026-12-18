/**
 * Formatting rules from 09-ux-ui-spec.md, in one place so they cannot drift.
 *
 * Probabilities to a whole percent. Points to one decimal. Every gain or loss
 * carries a sign or an arrow as well as a colour, because meaning is never
 * encoded in colour alone.
 */

export function pct(value: number): string {
  return `${Math.round(value * 100)}%`;
}

export function pctDelta(value: number): string {
  const points = value * 100;
  const sign = points > 0 ? "+" : points < 0 ? "−" : "";
  return `${sign}${Math.abs(points).toFixed(1)}pp`;
}

export function points(value: number, decimals = 1): string {
  return value.toFixed(decimals);
}

export function signedPoints(value: number, decimals = 1): string {
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return `${sign}${Math.abs(value).toFixed(decimals)}`;
}

export function signedInt(value: number): string {
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return `${sign}${Math.abs(value)}`;
}

export function money(value: number): string {
  return `£${value.toFixed(1)}m`;
}

/**
 * A points gap as it reads inside a sentence.
 *
 * Mini-leagues sit level on points all the time, and "0 points ahead" is not
 * something a person would ever say.
 */
export function pointsGapPhrase(gap: number): string {
  const points = Math.abs(gap);
  if (points === 0) return "level on points";
  return `${points} ${points === 1 ? "point" : "points"}`;
}

/**
 * How many people play FPL, for the homepage headline — "10.9 million".
 *
 * Rounded down, never up: the headline used to say 13 million when FPL's own
 * count was under 11, and a product whose pitch is true numbers cannot open by
 * inflating one. Without a count it says "millions", which is always true.
 */
export function managerCount(value: number | null | undefined): string {
  if (!value || value < 1_000_000) return "millions of";
  return `${(Math.floor(value / 100_000) / 10).toFixed(1)} million`;
}

export function ordinal(n: number): string {
  const rest = n % 100;
  if (rest >= 11 && rest <= 13) return `${n}th`;
  switch (n % 10) {
    case 1:
      return `${n}st`;
    case 2:
      return `${n}nd`;
    case 3:
      return `${n}rd`;
    default:
      return `${n}th`;
  }
}

/** "2d 04:11" — the countdown format used in the header and the dossier. */
export function countdown(msRemaining: number): string {
  if (msRemaining <= 0) return "Deadline passed";
  const totalSeconds = Math.floor(msRemaining / 1000);
  const days = Math.floor(totalSeconds / 86400);
  const hours = Math.floor((totalSeconds % 86400) / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  const clock = `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(
    seconds,
  ).padStart(2, "0")}`;
  return days > 0 ? `${days}d ${clock}` : clock;
}

/** A screen-reader friendly version of the countdown. */
export function countdownLabel(msRemaining: number): string {
  if (msRemaining <= 0) return "The deadline has passed";
  const totalMinutes = Math.floor(msRemaining / 60000);
  const days = Math.floor(totalMinutes / 1440);
  const hours = Math.floor((totalMinutes % 1440) / 60);
  const minutes = totalMinutes % 60;
  const parts: string[] = [];
  if (days) parts.push(`${days} day${days === 1 ? "" : "s"}`);
  if (hours) parts.push(`${hours} hour${hours === 1 ? "" : "s"}`);
  if (!days) parts.push(`${minutes} minute${minutes === 1 ? "" : "s"}`);
  return `${parts.join(", ")} until the deadline`;
}

export function timestamp(iso: string | null | undefined): string {
  if (!iso) return "unknown";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "unknown";
  return date.toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "UTC",
  });
}

export function shortDate(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
}

/**
 * Accepts a league URL or a bare id, because people paste the URL from the FPL
 * site far more often than they know what a league id is.
 */
export function parseLeagueId(input: string): number | null {
  const trimmed = input.trim();
  if (!trimmed) return null;

  const patterns = [
    /leagues\/(\d+)\/standings/i,
    /leagues-classic\/(\d+)/i,
    /league\/(\d+)/i,
    /^(\d+)$/,
  ];
  for (const pattern of patterns) {
    const match = trimmed.match(pattern);
    const captured = match?.[1];
    if (captured) {
      const id = Number.parseInt(captured, 10);
      if (Number.isSafeInteger(id) && id > 0) return id;
    }
  }

  const digits = trimmed.match(/(\d{2,})/);
  if (digits?.[1]) {
    const id = Number.parseInt(digits[1], 10);
    if (Number.isSafeInteger(id) && id > 0) return id;
  }
  return null;
}

/** What to say about input `parseLeagueId` could not read. */
export function leagueIdError(input: string): string {
  return input.trim()
    ? "That does not look like a league ID. Paste the number, or the whole URL from the FPL site."
    : "Paste your league ID or the league's URL from the FPL site first.";
}

/** Accepts an FPL entry URL or a bare manager id. */
export function parseEntryId(input: string): number | null {
  const trimmed = input.trim();
  if (!trimmed) return null;
  const match = trimmed.match(/entry\/(\d+)/i) ?? trimmed.match(/^(\d+)$/);
  const captured = match?.[1];
  if (!captured) return null;
  const id = Number.parseInt(captured, 10);
  return Number.isSafeInteger(id) && id > 0 ? id : null;
}

/** Colour class for a probability. Always paired with a number, never alone. */
export function oddsTone(p: number): string {
  if (p >= 0.6) return "text-you";
  if (p <= 0.25) return "text-rival";
  return "text-ink";
}

/**
 * "Needed per GW": extra points a gameweek, beyond what you are projected to
 * score, that would make finishing above this rival a coin flip. Defined once,
 * in the API (engine.simulator.points_per_gw_to_even); every screen renders it
 * through here so no screen can drift back to the raw gap / gameweeks.
 */
export function neededPerGw(needed: number | null | undefined): string {
  if (needed === null || needed === undefined) return "—";
  if (needed <= 0) return "On course";
  if (needed < 0.05) return "+<0.1";
  return `+${needed.toFixed(1)}`;
}

export const NEEDED_PER_GW_EXPLAINER =
  "Extra points a gameweek, beyond what you are projected to score, that would make finishing above them a coin flip.";

/**
 * Where you stand against a rival on points, from `gap_now` (you minus them):
 * "behind" means you are behind them. Copy keys off this, never off rank, so a
 * rival you lead is never told to be "caught".
 */
export function standing(gapNow: number): "behind" | "ahead" | "level" {
  if (gapNow < 0) return "behind";
  if (gapNow > 0) return "ahead";
  return "level";
}

/** "catch Dan" when you trail, "stay ahead of Dan" when you lead, "finish above Dan" when level. */
export function chaseVerb(gapNow: number, name: string): string {
  switch (standing(gapNow)) {
    case "behind":
      return `catch ${name}`;
    case "ahead":
      return `stay ahead of ${name}`;
    default:
      return `finish above ${name}`;
  }
}

export function varianceCopy(variance: string): string {
  switch (variance) {
    case "seek":
      return "Take risks they are not taking";
    case "suppress":
      return "Cover their picks, do not chase";
    default:
      return "Too close to call either way";
  }
}
