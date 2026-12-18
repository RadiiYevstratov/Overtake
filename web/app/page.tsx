import type { Metadata } from "next";
import Link from "next/link";

import { FounderOffer } from "@/components/founder-offer";
import { LeagueIdForm } from "@/components/league-id-form";
import { ButtonLink, Card, ProvenanceFooter, RuleHeading } from "@/components/ui";
import { serverFetchOptional } from "@/lib/api";
import { managerCount, pointsGapPhrase, timestamp } from "@/lib/format";
import { planCopy } from "@/lib/plans";
import { serverFetchPublic } from "@/lib/public-api";
import { DEFAULT_OG_IMAGE } from "@/lib/site";
import type { LeagueBoard, SeasonMeta } from "@/lib/types";

export async function generateMetadata(): Promise<Metadata> {
  const meta = await seasonMeta();
  return {
    title: "Overtake — beat the people in your FPL mini-league",
    description:
      "Every other FPL tool optimises your global rank. Nobody has a global rank framed on their wall. Overtake works out what it takes to finish above the specific people you actually play against.",
    alternates: { canonical: "/" },
    openGraph: {
      title: `Stop trying to beat ${managerCount(meta?.fpl_managers)} strangers.`,
      description:
        "Start beating the eight people in your league. Paste your league ID — no signup, no FPL password.",
      url: "/",
      images: [DEFAULT_OG_IMAGE],
    },
  };
}

export const revalidate = 3600;

/** One request per render: the page and its metadata share it. */
function seasonMeta() {
  // Decoration: without it the headline says "millions of", which is still true.
  return serverFetchOptional(() =>
    serverFetchPublic<SeasonMeta>("/meta/season", { revalidate: 1800 }),
  );
}

export default async function LandingPage() {
  const [meta, plans, demo] = await Promise.all([
    seasonMeta(),
    planCopy(),
    serverFetchOptional(() =>
      serverFetchPublic<LeagueBoard>("/leagues/demo", { revalidate: 300 }),
    ),
  ]);

  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(faqJsonLd()) }}
      />

      <FounderOffer />

      {/* ---------------------------------------------------------- hero */}
      <section className="mx-auto max-w-6xl px-4 pb-4 pt-14 sm:px-6 sm:pt-20">
        <div className="max-w-3xl">
          <h1 className="text-4xl font-bold leading-[1.08] tracking-tight sm:text-6xl">
            Stop trying to beat {managerCount(meta?.fpl_managers)} strangers.
            <span className="mt-2 block text-you">
              Start beating the eight people in your league.
            </span>
          </h1>
          <p className="mt-6 max-w-2xl text-lg leading-relaxed text-ink-dim">
            Every other FPL tool optimises your global rank. Nobody has a global rank
            framed on their wall. Overtake works out what it takes to finish above the
            specific people you actually play against.
          </p>
        </div>

        <div className="mt-9 max-w-2xl">
          <LeagueIdForm />
          <p className="mt-3 text-sm text-ink-faint">
            No signup. No FPL password. Ever.{" "}
            <Link
              href="/how-to/find-your-fpl-league-id"
              className="underline underline-offset-2 hover:text-ink-dim"
            >
              Where do I find my league ID?
            </Link>
          </p>
          {/* The one thing the page was missing: of the people arriving from a
              search, 98% never typed an ID — it is not a number you have to
              hand. This is the way in for all of them, so it is a button and
              not a footnote. Deliberately not louder than the field above it:
              someone who has their ID should still go straight there. */}
          <div className="mt-6 flex flex-wrap items-center gap-x-4 gap-y-2">
            <ButtonLink
              href="/demo"
              variant="secondary"
              className="min-h-[52px] border-you-dim bg-[#0f1f19] px-6 text-base font-semibold text-you hover:border-you hover:bg-[#13291f] hover:text-you"
            >
              See a live demo →
            </ButtonLink>
            <span className="text-sm text-ink-faint">
              A real mini-league. No ID, no signup.
            </span>
          </div>
        </div>

        <WorkedExample board={demo} />
      </section>

      {/* ------------------------------------------------------- problem */}
      <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6">
        <div className="grid gap-10 md:grid-cols-2 md:gap-16">
          <div>
            <RuleHeading>The problem</RuleHeading>
            <p className="text-xl leading-relaxed text-ink">
              You&apos;re 40 points behind. So you read the tips, you buy the template,
              and you finish 40 points behind.
            </p>
            <p className="mt-4 text-lg leading-relaxed text-ink-dim">
              Copying the field is how you stay where you are.
            </p>
          </div>
          <div>
            <RuleHeading>What Overtake does</RuleHeading>
            <p className="text-lg leading-relaxed text-ink-dim">
              Overtake reads your league from the official FPL API, simulates the
              remaining season{" "}
              <span className="num text-ink">
                {(meta?.simulations?.n_sims ?? 20000).toLocaleString("en-GB")}
              </span>{" "}
              times against every rival&apos;s real squad, and ranks your options by how
              much they close the gap — not by expected points.
            </p>
          </div>
        </div>
      </section>

      {/* ---------------------------------------------------- how it works */}
      <section className="border-y border-border bg-surface/40">
        <div className="mx-auto max-w-6xl px-4 py-16 sm:px-6">
          <RuleHeading>How it works</RuleHeading>
          <ol className="grid gap-6 sm:grid-cols-2 lg:grid-cols-4">
            {[
              {
                n: "1",
                title: "Paste your league ID",
                body: "Or the URL from the FPL site. No account needed to see your chances.",
              },
              {
                n: "2",
                title: "We pull every rival's squad",
                body: "From the public FPL API. Read-only, and never your password.",
              },
              {
                n: "3",
                title: "We simulate the rest of the season",
                body: "Twenty thousand times, against their actual players and chips.",
              },
              {
                n: "4",
                title: "You get one clear move",
                body: "Before each deadline, with what it costs if it goes wrong.",
              },
            ].map((step) => (
              <li key={step.n}>
                <Card className="h-full p-5">
                  <div className="num text-sm font-semibold text-you">{step.n}</div>
                  <h3 className="mt-3 font-semibold text-ink">{step.title}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-ink-dim">
                    {step.body}
                  </p>
                </Card>
              </li>
            ))}
          </ol>
        </div>
      </section>

      {/* ------------------------------------------------------------- AI */}
      <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6">
        <div className="grid gap-10 md:grid-cols-2 md:gap-16">
          <div>
            <RuleHeading>The AI part, honestly</RuleHeading>
            <p className="text-lg leading-relaxed text-ink-dim">
              The maths is a simulation, not a chatbot. The AI&apos;s job is to tell you
              what the simulation means, in a sentence you can act on before the
              deadline.{" "}
              <span className="text-ink">
                It never invents a number: every figure in every brief is checked against
                the simulation that produced it.
              </span>{" "}
              If that check fails, you get the numbers plainly instead of prose. The
              product is allowed to be less impressive. It is never allowed to be wrong.
            </p>
          </div>
          <div>
            <RuleHeading>What we never do</RuleHeading>
            <ul className="space-y-3 text-lg leading-relaxed text-ink-dim">
              <li>
                <span className="text-ink">We never ask for your FPL password.</span> We
                only read data that is already public on the FPL website.
              </li>
              <li>
                <span className="text-ink">We never touch your team.</span> Overtake has
                no write access to anything.
              </li>
              <li>
                <span className="text-ink">This is not gambling.</span> No betting
                prices, no stakes, no bookmakers. Ever.
              </li>
            </ul>
          </div>
        </div>
      </section>

      {/* -------------------------------------------------------- pricing */}
      <section className="border-y border-border bg-surface/40">
        <div className="mx-auto max-w-6xl px-4 py-16 sm:px-6">
          <RuleHeading>Pricing</RuleHeading>
          <div className="grid gap-4 md:grid-cols-3">
            <PlanCard
              name="Free"
              price="€0"
              cadence="always"
              features={[
                "One league",
                "Live league board with win probabilities",
                "One rival dossier a season",
                "Shareable league card",
              ]}
            />
            <PlanCard
              name="Pro monthly"
              price={plans.monthly}
              cadence="a month"
              features={[
                "Every rival, every league",
                "Deadline Brief, in-app and by email",
                "The Overtake Simulator",
                "Chip planner and Ask-the-Gaffer",
              ]}
            />
            <PlanCard
              name="Season pass"
              price={plans.season}
              cadence={plans.seasonCadence}
              highlight
              features={[
                "Everything in Pro",
                "One payment, no renewal decision",
                "No auto-renew, no surprises",
                "Cheaper than one bad −8 hit",
              ]}
            />
          </div>
          <p className="mt-5 text-sm text-ink-faint">
            Cancel in one click and keep access to the end of the period. Full refund on
            request within 14 days, no questions.
          </p>
        </div>
      </section>

      {/* ------------------------------------------------------------ FAQ */}
      <section className="mx-auto max-w-3xl px-4 py-16 sm:px-6">
        <RuleHeading>Questions people actually ask</RuleHeading>
        <dl className="space-y-6">
          {FAQ.map((item) => (
            <div key={item.q}>
              <dt className="font-semibold text-ink">{item.q}</dt>
              <dd className="mt-1.5 leading-relaxed text-ink-dim">{item.a}</dd>
            </div>
          ))}
        </dl>
      </section>

      {/* ------------------------------------------------------ final CTA */}
      <section className="mx-auto max-w-3xl px-4 pb-20 text-center sm:px-6">
        <h2 className="text-3xl font-bold tracking-tight sm:text-4xl">
          Paste your league ID. See who you can still catch.
        </h2>
        <div className="mx-auto mt-8 max-w-xl text-left">
          <LeagueIdForm />
        </div>
      </section>
    </>
  );
}

/**
 * A real duel from the demo league, not an illustration.
 *
 * This card used to be labelled "Live example" over four numbers typed into
 * the source — 18%, 71%, +3.7, and two invented names. It now renders one real
 * league's actual simulation, or nothing at all if that league cannot be read.
 */
function WorkedExample({ board }: { board: LeagueBoard | null }) {
  const you = board?.rows.find((row) => row.is_you) ?? null;
  if (!board || !you) return null;

  const index = board.rows.indexOf(you);
  const ahead = board.rows[index - 1];
  const behind = board.rows[index + 1];
  const chase = ahead?.odds_vs_you ?? null;
  const hold = behind?.odds_vs_you ?? null;
  if (!ahead || !chase) return null;

  return (
    <Card className="mt-12 max-w-2xl p-5">
      <div className="mb-4 flex items-center gap-3">
        <span className="text-[11px] font-semibold uppercase tracking-[0.14em] text-ink-faint">
          A real league, right now
        </span>
        <span className="h-px flex-1 bg-border" aria-hidden="true" />
      </div>
      <p className="text-lg leading-relaxed">
        You are{" "}
        <span className="num font-semibold text-rival">
          {Math.round(chase.p_above * 100)}%
        </span>{" "}
        to finish above {ahead.manager.player_name}
        {behind && hold ? (
          <>
            {" · "}
            <span className="num font-semibold text-you">
              {Math.round(hold.p_above * 100)}%
            </span>{" "}
            above {behind.manager.player_name}
          </>
        ) : null}
      </p>
      <p className="mt-2 leading-relaxed text-ink-dim">
        {ahead.manager.player_name} is{" "}
        <span className="num text-ink">
          {pointsGapPhrase(you.manager.total - ahead.manager.total)}
        </span>
        {you.manager.total === ahead.manager.total
          ? ", ahead on the tiebreak"
          : " ahead"}
        , with <span className="num text-ink">{board.rows.length - 1}</span> rivals in
        the league.{" "}
        <Link href="/demo" className="underline underline-offset-2 hover:text-ink">
          See the whole board
        </Link>
      </p>
      <div className="mt-4 border-t border-border pt-3">
        <ProvenanceFooter
          nSims={board.provenance.n_sims}
          seed={board.provenance.seed}
          computedAt={timestamp(board.provenance.computed_at)}
          mae={board.provenance.projection_mae}
          maeGameweeks={board.provenance.projection_gameweeks}
          runId={board.provenance.run_id}
        />
      </div>
    </Card>
  );
}

function PlanCard({
  name,
  price,
  cadence,
  features,
  highlight,
}: {
  name: string;
  price: string;
  cadence: string;
  features: string[];
  highlight?: boolean;
}) {
  return (
    <Card
      className={`flex h-full flex-col p-6 ${highlight ? "border-you-dim" : ""}`}
    >
      {highlight ? (
        <span className="mb-3 inline-flex w-fit rounded-full border border-you-dim px-2.5 py-1 text-[11px] font-medium text-you">
          Most people pick this
        </span>
      ) : null}
      <h3 className="text-sm font-semibold uppercase tracking-wider text-ink-faint">
        {name}
      </h3>
      <p className="mt-2">
        <span className="num text-3xl font-semibold text-ink">{price}</span>{" "}
        <span className="text-sm text-ink-faint">{cadence}</span>
      </p>
      <ul className="mt-5 flex-1 space-y-2 text-sm text-ink-dim">
        {features.map((feature) => (
          <li key={feature} className="flex gap-2">
            <span aria-hidden="true" className="text-you">
              ✓
            </span>
            <span>{feature}</span>
          </li>
        ))}
      </ul>
      <Link
        href="/pricing"
        className="mt-6 inline-flex min-h-[44px] items-center justify-center rounded-[8px] border border-border-strong px-4 py-2.5 text-sm transition-colors hover:border-ink-faint"
      >
        See full pricing
      </Link>
    </Card>
  );
}

const FAQ = [
  {
    q: "Is this gambling?",
    a: "No. There are no betting prices, no stakes, no pots and no bookmaker links, and there never will be. Overtake analyses a free-to-enter game of skill and expresses everything as a probability against a named person.",
  },
  {
    q: "Is it allowed?",
    a: "We only read pages that are already public on the FPL website, we never authenticate as you, and we never write anything to your account. We do not ask for your FPL password and would refuse it if offered.",
  },
  {
    q: "How accurate are the projections?",
    a: "Honestly: they are the weakest part of the stack, and we publish our measured error next to every number so you can judge for yourself. We do not compete with Opta-licensed projections — projections are an input here, and rival-relative simulation is the product.",
  },
  {
    q: "What happens in the summer?",
    a: "Season passes cover August to May. There is no product in June and July, so we do not charge for it, and we will email you in July when the next season is close.",
  },
  {
    q: "Can I cancel?",
    a: "One click in the billing portal, no retention interrogation, and you keep access to the end of the period you paid for.",
  },
] as const;

function faqJsonLd() {
  return {
    "@context": "https://schema.org",
    "@type": "FAQPage",
    mainEntity: FAQ.map((item) => ({
      "@type": "Question",
      name: item.q,
      acceptedAnswer: { "@type": "Answer", text: item.a },
    })),
  };
}
