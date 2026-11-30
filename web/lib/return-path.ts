/**
 * Where a visitor goes back to after signing in.
 *
 * A signed-out visitor who opens a signed-in page is sent to /signin with the
 * page they asked for as `next`, and signing in takes them back there. Anyone
 * can hand someone a /signin?next=… link, so every `next` is untrusted: only a
 * path on this site survives, and anything else falls back to a safe default.
 *
 * Pure, with no imports, so middleware can share it and it can be unit-tested.
 */

/**
 * The path and query the visitor asked for, set by middleware on requests for
 * signed-in pages. A server component cannot see its own URL, and without this
 * the /app layout could only send a signed-out visitor back to /app. Middleware
 * always overwrites whatever the browser sent under this name.
 */
export const REQUESTED_PATH_HEADER = "x-overtake-requested-path";

/** Where sign-in lands when there is no usable `next`. */
export const APP_HOME = "/app";

/**
 * The API refuses a sign-in request whose next_path is longer than this
 * (MagicLinkRequest in api/overtake/routes/schemas.py). A longer `next` is
 * dropped here, so it costs the visitor their place but not their sign-in.
 */
export const MAX_NEXT_LENGTH = 200;

/** Stands in for this site's origin, so the check needs no configuration. */
const PROBE_ORIGIN = "https://same-site.invalid";

/**
 * `raw` as a path on this site (path and query, no fragment), or null.
 *
 * "//host" and "/\host" are other sites to a browser, and browsers drop tabs
 * and newlines before deciding, so those are refused outright. A path is then
 * resolved against a stand-in origin and kept only if it stays there.
 */
export function sameSitePath(raw: unknown): string | null {
  if (typeof raw !== "string" || raw.length > MAX_NEXT_LENGTH) return null;
  if (!raw.startsWith("/") || raw.startsWith("//") || raw.includes("\\")) return null;
  // Controls and whitespace have no place in a path we produced ourselves.
  if (Array.from(raw).some((char) => char <= " " || char === "\u007f")) return null;

  let url: URL;
  try {
    url = new URL(raw, PROBE_ORIGIN);
  } catch {
    return null;
  }
  if (url.origin !== PROBE_ORIGIN) return null;

  const path = `${url.pathname}${url.search}`;
  return path.length <= MAX_NEXT_LENGTH ? path : null;
}

/** Whether `path` is the signed-in app or a page inside it. */
function isAppPath(path: string): boolean {
  const pathname = path.split("?", 1)[0]!;
  return pathname === APP_HOME || pathname.startsWith(`${APP_HOME}/`);
}

/**
 * Where to bring back a signed-out visitor who asked for `requested`.
 *
 * Only a page under /app: this is for the signed-in pages' own redirect, and a
 * request header is no place to take any other destination from. A query too
 * long to carry is dropped rather than losing the page.
 */
export function appReturnPath(requested: unknown): string {
  if (typeof requested !== "string") return APP_HOME;
  const path = sameSitePath(requested) ?? sameSitePath(requested.split("?", 1)[0]);
  return path !== null && isAppPath(path) ? path : APP_HOME;
}

/** The sign-in page, set to come back to `next`. */
export function signInPath(next: string): string {
  return `/signin?next=${encodeURIComponent(next)}`;
}
