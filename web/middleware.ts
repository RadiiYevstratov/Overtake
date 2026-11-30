import { NextResponse, type NextRequest } from "next/server";

import { REQUESTED_PATH_HEADER } from "@/lib/return-path";

/**
 * Two jobs, each on its own paths.
 *
 * /api/v1: browser calls to the API go through the rewrite, so they too leave
 * from this server's address — and the API rate-limits signed-out visitors by
 * address, sign-in emails included. Vouch for the visitor's own, as serverFetch
 * does.
 *
 * /app: tell the signed-in pages which path was asked for, so a signed-out
 * visitor is sent to sign in and then back to that page, not to the dashboard.
 *
 * Either way, always strip whatever the browser sent under these names, so a
 * visitor can never choose their own rate-limit identity or return path.
 *
 * The proxy header names are repeated rather than imported: middleware is
 * bundled on its own, and lib/api pulls in server-only modules. lib/return-path
 * imports nothing, so it is safe here.
 */
export function middleware(request: NextRequest) {
  const forwarded = new Headers(request.headers);
  forwarded.delete("x-overtake-client-ip");
  forwarded.delete("x-overtake-proxy-secret");
  forwarded.delete(REQUESTED_PATH_HEADER);

  const { pathname, search } = request.nextUrl;
  if (pathname.startsWith("/api/")) {
    const secret = process.env.INTERNAL_PROXY_SECRET;
    const visitor = request.headers.get("fly-client-ip");
    if (secret && visitor) {
      forwarded.set("x-overtake-client-ip", visitor);
      forwarded.set("x-overtake-proxy-secret", secret);
    }
  } else {
    // nextUrl has already lost Next's own `_rsc` marker, so a client-side
    // navigation reports the same path as a full page load.
    forwarded.set(REQUESTED_PATH_HEADER, `${pathname}${search}`);
  }

  return NextResponse.next({ request: { headers: forwarded } });
}

export const config = { matcher: ["/api/v1/:path*", "/app/:path*"] };
