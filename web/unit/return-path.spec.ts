import { expect, test } from "@playwright/test";

import {
  APP_HOME,
  appReturnPath,
  MAX_NEXT_LENGTH,
  sameSitePath,
  signInPath,
} from "@/lib/return-path";

test.describe("a signed-out visitor to a signed-in page", () => {
  test("comes back to the page they asked for, not the dashboard", () => {
    // The Deadline Brief email links to /app/brief: an expired session must
    // land the reader on the brief after signing in.
    expect(signInPath(appReturnPath("/app/brief"))).toBe("/signin?next=%2Fapp%2Fbrief");
    expect(appReturnPath("/app/account")).toBe("/app/account");
    expect(appReturnPath("/app/leagues")).toBe("/app/leagues");
    expect(appReturnPath("/app/chips")).toBe("/app/chips");
    expect(appReturnPath("/app")).toBe("/app");
  });

  test("keeps the query, so a filtered page comes back filtered", () => {
    expect(appReturnPath("/app/funnel?days=7&me=1")).toBe("/app/funnel?days=7&me=1");
    expect(signInPath(appReturnPath("/app/funnel?days=7&me=1"))).toBe(
      "/signin?next=%2Fapp%2Ffunnel%3Fdays%3D7%26me%3D1",
    );
  });

  test("goes to the dashboard when the path is missing", () => {
    expect(appReturnPath(null)).toBe(APP_HOME);
    expect(appReturnPath(undefined)).toBe(APP_HOME);
    expect(appReturnPath("")).toBe(APP_HOME);
  });

  test("is only ever sent somewhere under /app", () => {
    for (const elsewhere of [
      "/pricing",
      "/l/123",
      "/application",
      "/apps",
      "/signin?next=/app",
      "/app/../pricing",
      "/app/%2e%2e/pricing",
    ]) {
      expect(appReturnPath(elsewhere), elsewhere).toBe(APP_HOME);
    }
  });

  test("is never sent off the site, whatever the header says", () => {
    for (const offSite of [
      "https://evil.example/app",
      "//evil.example/app",
      "/\\evil.example/app",
      "\\\\evil.example/app",
      "/\t/evil.example/app",
      "/\n/evil.example",
      "javascript:alert(1)",
      "app/brief",
    ]) {
      expect(appReturnPath(offSite), JSON.stringify(offSite)).toBe(APP_HOME);
    }
  });

  test("keeps the page and drops a query too long to carry", () => {
    const query = `?q=${"x".repeat(MAX_NEXT_LENGTH)}`;
    expect(appReturnPath(`/app/brief${query}`)).toBe("/app/brief");
  });
});

test.describe("a sign-in link's next", () => {
  test("honours any page on this site, not just the app", () => {
    // A visitor blocked on a dossier returns to that dossier.
    expect(sameSitePath("/l/123/vs/456?entry=9")).toBe("/l/123/vs/456?entry=9");
    expect(sameSitePath("/pricing")).toBe("/pricing");
    expect(sameSitePath("/app/brief")).toBe("/app/brief");
  });

  test("drops the fragment, which the server never sees anyway", () => {
    expect(sameSitePath("/app/brief#move")).toBe("/app/brief");
  });

  test("is resolved as the browser would resolve it", () => {
    expect(sameSitePath("/app/../pricing")).toBe("/pricing");
  });

  test("refuses anything a browser would take to another site", () => {
    for (const offSite of [
      "https://evil.example",
      "http:evil.example",
      "//evil.example",
      "///evil.example",
      "/\\evil.example",
      "/\t/evil.example",
      "/\r\n/evil.example",
      " /evil",
      "/ /evil",
      "javascript:alert(1)",
      "data:text/html,hi",
      "evil.example",
      "",
    ]) {
      expect(sameSitePath(offSite), JSON.stringify(offSite)).toBeNull();
    }
  });

  test("refuses what is not a single string", () => {
    expect(sameSitePath(undefined)).toBeNull();
    expect(sameSitePath(null)).toBeNull();
    expect(sameSitePath(["/app/brief", "//evil.example"])).toBeNull();
    expect(sameSitePath(42)).toBeNull();
  });

  test("refuses a path longer than the API will take, rather than failing the sign-in", () => {
    const longest = `/${"a".repeat(MAX_NEXT_LENGTH - 1)}`;
    expect(sameSitePath(longest)).toBe(longest);
    expect(sameSitePath(`${longest}a`)).toBeNull();
  });
});
