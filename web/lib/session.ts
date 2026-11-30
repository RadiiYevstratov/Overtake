import { cookies, headers } from "next/headers";
import { redirect } from "next/navigation";

import { serverFetchOrNull } from "@/lib/api";
import { appReturnPath, REQUESTED_PATH_HEADER, signInPath } from "@/lib/return-path";
import type { Me } from "@/lib/types";

/** The API's session cookie. Matches SESSION_COOKIE_NAME in core/security.py. */
const SESSION_COOKIE = "overtake_session";

/**
 * Whether this request carries a session at all.
 *
 * Public pages ask the API who the visitor is so the header can greet them. For
 * a visitor with no session cookie there is nothing to ask about, and the answer
 * is a round-trip that writes a rate-limit row — which wakes a database that
 * scales to zero and bills by the hour. Search-engine crawlers walk the public
 * pages all day and are signed out by definition, so that was most of it.
 *
 * Cheap and honest: no cookie, no session, and the page renders signed out
 * exactly as it would have.
 */
export async function hasSession(): Promise<boolean> {
  return (await cookies()).has(SESSION_COOKIE);
}

/**
 * The signed-in visitor, or a redirect to sign in that comes back to the page
 * they asked for — the brief, from the Deadline Brief email, not the dashboard.
 *
 * The /app layout and every page under it call this, each for itself: Next
 * renders a layout alongside its page rather than before it, and keeps the
 * layout as it was when moving between pages beneath it, so a check in the
 * layout alone neither guards the page nor runs on every visit.
 */
export async function requireMe(): Promise<Me> {
  const me = await serverFetchOrNull<Me>("/me");
  if (!me) {
    const requested = (await headers()).get(REQUESTED_PATH_HEADER);
    redirect(signInPath(appReturnPath(requested)));
  }
  return me;
}
