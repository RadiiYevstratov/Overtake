import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";

import { LeagueIdForm } from "@/components/league-id-form";
import { LeagueTable } from "@/components/league-table";
import { Card, ErrorState, ProvenanceFooter, RuleHeading } from "@/components/ui";
import { ViewTracker } from "@/components/view-tracker";
import { serverFetchOptional } from "@/lib/api";
import { pointsGapPhrase, timestamp } from "@/lib/format";
import { serverFetchPublic } from "@/lib/public-api";
import type { LeagueBoard } from "@/lib/types";

export const metadata: Metadata = {
  title: "See a real league board",
  description:
    "What Overtake actually shows you: a real FPL mini-league, simulated to the end of the season, with the probability that you finish above each specific rival. No league ID and no account needed.",
  alternates: { canonical: "/demo" },
};

/**
 * Five minutes. The board behind this moves when a gameweek is scored, and a
 * visitor is looking at it to understand the columns, not to track a title race.
 */
export const revalidate = 300;

export default async function DemoPage() {
  const board = await serverFetchOptional(() =>
    serverFetchPublic<LeagueBoard>("/leagues/demo", { revalidate: 300 }),
  );

  const you = board?.rows.find((row) => row.is_you) ?? null;
  const above = board && you ? board.rows.indexOf(you) : 0;
  // The nearest manager above the viewer. The notes below quote this row's
  // real percentage rather than an illustration, so a reader can check every
  // claim against the table they just looked at.
  const ahead = above > 0 && board ? board.rows[above - 1] : undefined;
  const chase = ahead?.odds_vs_you ?? null;
  const chasePct = chase ? Math.round(chase.p_above * 100) : null;
  const chaseGap =
    ahead && you ? Math.abs(you.manager.total - ahead.manager.total) : null;

  return (
    <div className="mx-auto max-w-5xl px-4 py-14 sm:px-6">
      <ViewTracker event="page_view" props={{ page: "demo" }} />

      <h1 className="text-4xl font-bold tracking-tight">
        This is what you get, before you type anything
      </h1>
      <p className="mt-4 max-w-2xl text-lg leading-relaxed text-ink-dim">
        One real mini-league from this season, read from the public FPL API and
        simulated to the final whistle. Every number below is the real output. The
        names are not: they are replaced, because the people in it did not sign up
        to be an advertisement.
      </p>

      {board === null ? (
        <div className="mt-10">
          <ErrorState
            title="The example league is not available right now"
            message="This happens while a gameweek is being scored. You can still paste your own league ID below — that path does not depend on the example."
          />
        </div>
      ) : (
        <>
          <section className="mt-10">
            <RuleHeading>The board</RuleHeading>
            {you ? (
              <p className="mb-5 text-2xl leading-snug sm:text-3xl">
                You are <span className="num font-semibold">{you.manager.player_name}</span>
                , {ordinal(above + 1)} of{" "}
                <span className="num">{board.rows.length}</span>.{" "}
                {board.catchable_count ? (
                  <>
                    <span className="num font-semibold text-you">
                      {board.catchable_count}
                    </span>{" "}
                    of the <span className="num">{above}</span>{" "}
                    {above === 1 ? "manager" : "managers"} above{" "}
                    {board.catchable_count === 1 ? "is" : "are"} still catchable.
                  </>
                ) : (
                  <>Nobody above is realistically catchable on current form.</>
                )}
              </p>
            ) : null}

            {/* No dossiers to open here, so the rows do not pretend to be links. */}
            <LeagueTable board={board} hrefFor={() => null} />

            <div className="mt-4">
              <ProvenanceFooter
                nSims={board.provenance.n_sims}
                seed={board.provenance.seed}
                computedAt={timestamp(board.provenance.computed_at)}
                mae={board.provenance.projection_mae}
                maeGameweeks={board.provenance.projection_gameweeks}
                runId={board.provenance.run_id}
              />
            </div>
          </section>

          <section className="mt-14">
            <RuleHeading>How to read it</RuleHeading>
            <ol className="grid gap-4 sm:grid-cols-2">
              <Note
                n="1"
                title="The percentage is the whole point"
                body={
                  ahead && chasePct !== null && chaseGap !== null
                    ? `The ${chasePct}% beside ${ahead.manager.player_name} is not a rating or a form score. It is the share of simulated seasons in which the viewer finishes above that one person: ${chasePct} in every 100. ${chaseGap === 0 ? `They are level on points today` : `Being ${pointsGapPhrase(chaseGap)} behind is today's fact`}; this is the forecast.`
                    : "It is not a rating or a form score. It is the share of simulated seasons in which you finish above that one specific person — which is a different question from how far off the lead you are."
                }
              />
              <Note
                n="2"
                title="Gap is today, the percentage is the end of May"
                body="A 40-point gap in December is not the same 40 points in April. The two columns disagree on purpose: one is where the league stands today, the other is where the simulation says it ends."
              />
              <Note
                n="3"
                title="Catchable has a definition"
                body={
                  board.catchable_count !== null && above > 0
                    ? `At least a 1-in-20 (5%) chance of finishing above them. ${board.catchable_count} of the ${above} managers above the viewer clear that bar — we would rather say which ones are gone than let anyone chase all ${above}.`
                    : "At least a 1-in-20 (5%) chance of finishing above them. We would rather say which rivals are gone than let you chase every one of them."
                }
              />
              <Note
                n="4"
                title="Projected total is the average, not the hope"
                body="The mean final score across every simulated season — so it sits below the lucky runs and above the bad ones, and it will not match any single season you can imagine."
              />
              <Note
                n="5"
                title="The footer is there to be checked"
                body="Number of simulations, the seed, when it ran, and the projection model's measured error over recent gameweeks. Same seed and same inputs means the same numbers, so you can hold us to a figure we showed you."
              />
              <Note
                n="6"
                title="What is behind a rival's percentage"
                body="In your own league each percentage opens a dossier on that manager: their squad against yours, the players only they own, their transfer habits, and the one move that shifts the duel most. That is the part this page cannot show you with the names taken out."
              />
            </ol>
          </section>
        </>
      )}

      <section className="mt-16">
        <RuleHeading>Now do it with yours</RuleHeading>
        <Card className="p-6">
          <p className="max-w-2xl leading-relaxed text-ink-dim">
            Your own league takes one number and about ten seconds. No signup, no FPL
            password, and the first dossier is free every season.
          </p>
          <div className="mt-5 max-w-2xl">
            <LeagueIdForm />
            <p className="mt-3 text-sm text-ink-faint">
              <Link
                href="/how-to/find-your-fpl-league-id"
                className="underline underline-offset-2 hover:text-ink-dim"
              >
                Where do I find my league ID?
              </Link>{" "}
              ·{" "}
              <Link
                href="/how-it-works"
                className="underline underline-offset-2 hover:text-ink-dim"
              >
                What happens to the numbers underneath
              </Link>
            </p>
          </div>
        </Card>
      </section>
    </div>
  );
}

function Note({ n, title, body }: { n: string; title: string; body: ReactNode }) {
  return (
    <li>
      <Card className="flex h-full gap-4 p-5">
        <span className="num shrink-0 text-sm font-semibold text-you">{n}</span>
        <div>
          <h3 className="font-semibold text-ink">{title}</h3>
          <p className="mt-1.5 text-sm leading-relaxed text-ink-dim">{body}</p>
        </div>
      </Card>
    </li>
  );
}

function ordinal(n: number): string {
  const suffix =
    n % 100 >= 11 && n % 100 <= 13
      ? "th"
      : n % 10 === 1
        ? "st"
        : n % 10 === 2
          ? "nd"
          : n % 10 === 3
            ? "rd"
            : "th";
  return `${n}${suffix}`;
}
