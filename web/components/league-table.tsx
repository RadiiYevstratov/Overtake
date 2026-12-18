import Link from "next/link";

import { Card, cx } from "@/components/ui";
import { boardSegments } from "@/lib/board";
import { ordinal, signedInt } from "@/lib/format";
import type { LeagueBoard, LeagueBoardRow } from "@/lib/types";

/**
 * Links to rival pages are not prefetched: a rival page's title is built from
 * its dossier, so a prefetch costs a dossier read against the visitor's hourly
 * allowance, and the board links every rival twice (table and cards).
 *
 * The board. Your chance of finishing above each manager is the entire reason
 * this page exists, so it is the column that survives on a phone. Headings are
 * plain words, not notation: "P(wins)" reads like a spreadsheet to someone who
 * came from a group chat.
 *
 * A real `<table>` with scope attributes, not a grid of divs — a screen reader
 * has to be able to read "Dan, 44 points behind, 18 percent" as a row.
 */
export function LeagueTable({
  board,
  /**
   * Where a rival's row points. Returning null renders the row unlinked, which
   * is what the anonymised demo board needs: it has no dossiers to open.
   */
  hrefFor = (board, row) => `/l/${board.league.id}/vs/${row.manager.entry_id}?you=${board.you}`,
}: {
  board: LeagueBoard;
  hrefFor?: (board: LeagueBoard, row: LeagueBoardRow) => string | null;
}) {
  const hasYou = board.you !== null;
  const yourIndex = board.rows.findIndex((row) => row.is_you);
  const yourTotal = board.rows.find((row) => row.is_you)?.manager.total ?? null;
  // From the points in this table, so the two columns can never disagree.
  const gapTo = (total: number) => (yourTotal === null ? null : yourTotal - total);

  const mobileCard = (row: LeagueBoardRow, index: number) => {
    const odds = row.odds_vs_you;
    const href = hrefFor(board, row);
    const inner = (
      <>
        <div className="flex items-baseline gap-2">
          <span className="num text-sm text-ink-faint">{index + 1}</span>
          <span
            className={cx("truncate font-medium", row.is_you ? "text-you" : "text-ink")}
          >
            {row.manager.player_name}
          </span>
          {row.is_you ? (
            <span className="text-[10px] uppercase tracking-wider text-you">you</span>
          ) : null}
        </div>
        <div className="mt-0.5 truncate text-sm text-ink-dim">{row.manager.team_name}</div>
        <div className="num mt-1 text-xs text-ink-faint">
          {row.manager.total} pts
          {hasYou && !row.is_you ? ` · ${signedInt(gapTo(row.manager.total) ?? 0)} gap` : ""}
          {` · proj. ${Math.round(row.expected_total).toLocaleString("en-GB")}`}
          {odds && !row.is_you ? ` · ${Math.round(row.p_win * 100)}% to win` : ""}
        </div>
      </>
    );

    return (
      <li key={row.manager.entry_id}>
        <Card
          className={cx(
            "flex items-center gap-4 p-4",
            row.is_you && "border-you-dim bg-[#0f1f19]",
          )}
        >
          {odds && !row.is_you && href ? (
            <Link
              prefetch={false}
              href={href}
              className="flex min-w-0 flex-1 flex-col"
            >
              {inner}
            </Link>
          ) : (
            <div className="min-w-0 flex-1">{inner}</div>
          )}
          <div className="shrink-0 text-right">
            {row.is_you ? (
              <span className="num text-sm text-ink-faint">—</span>
            ) : odds ? (
              <>
                <div
                  className={cx(
                    "num text-2xl font-semibold",
                    odds.p_above >= 0.6
                      ? "text-you"
                      : odds.p_above <= 0.25
                        ? "text-rival"
                        : "text-ink",
                  )}
                >
                  {Math.round(odds.p_above * 100)}%
                </div>
                <div className="ml-auto max-w-[5.5rem] text-[10px] uppercase leading-tight tracking-wider text-ink-faint">
                  you finish above
                </div>
              </>
            ) : (
              <>
                <div className="num text-xl text-ink-dim">{Math.round(row.p_win * 100)}%</div>
                <div className="text-[10px] uppercase tracking-wider text-ink-faint">
                  to win
                </div>
              </>
            )}
          </div>
        </Card>
      </li>
    );
  };

  return (
    <>
      {/* Desktop: the full table. */}
      <Card className="hidden overflow-hidden md:block">
        <div className="scroll-x">
          <table className="w-full border-collapse text-sm">
            <caption className="sr-only">
              {board.league.name} standings with your chance of finishing above each
              manager
            </caption>
            <thead>
              <tr className="border-b border-border text-left text-[11px] uppercase tracking-wider text-ink-faint">
                <th scope="col" className="px-4 py-3 font-semibold">
                  #
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Manager
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Team
                </th>
                <th scope="col" className="px-4 py-3 text-right font-semibold">
                  Points
                </th>
                {hasYou ? (
                  <>
                    <th scope="col" className="px-4 py-3 text-right font-semibold">
                      Gap
                    </th>
                    <th scope="col" className="px-4 py-3 text-right font-semibold">
                      Chance you finish above
                    </th>
                  </>
                ) : null}
                <th scope="col" className="px-4 py-3 text-right font-semibold">
                  <abbr title="Average simulated final total: points so far plus the rest of the season, projected from their actual squad, chips and habits">
                    Projected
                  </abbr>
                </th>
                <th scope="col" className="px-4 py-3 text-right font-semibold">
                  <abbr title="Chance of finishing top of the league at the end of the season">
                    Chance to win
                  </abbr>
                </th>
                <th scope="col" className="px-4 py-3 text-right font-semibold">
                  Trend
                </th>
              </tr>
            </thead>
            <tbody>
              {board.rows.map((row, index) => {
                const odds = row.odds_vs_you;
                return (
                  <tr
                    key={row.manager.entry_id}
                    className={cx(
                      "border-b border-border/60 last:border-0",
                      row.is_you && "bg-[#0f1f19]",
                    )}
                  >
                    <td className="num px-4 py-3 text-ink-faint">{index + 1}</td>
                    <th
                      scope="row"
                      className={cx(
                        "px-4 py-3 text-left font-medium",
                        row.is_you ? "text-you" : "text-ink",
                      )}
                    >
                      {row.manager.player_name}
                      {row.is_you ? (
                        <span className="ml-2 text-[11px] font-normal uppercase tracking-wider text-you">
                          you
                        </span>
                      ) : null}
                    </th>
                    <td className="px-4 py-3 text-ink-dim">{row.manager.team_name}</td>
                    <td className="num px-4 py-3 text-right">{row.manager.total}</td>
                    {hasYou ? (
                      <>
                        <td className="num px-4 py-3 text-right text-ink-dim">
                          {row.is_you ? "—" : signedInt(gapTo(row.manager.total) ?? 0)}
                        </td>
                        <td className="num px-4 py-3 text-right">
                          {row.is_you ? (
                            "—"
                          ) : odds ? (
                            <ProbabilityCell
                              href={hrefFor(board, row)}
                              p={odds.p_above}
                            >
                              {Math.round(odds.p_above * 100)}%
                            </ProbabilityCell>
                          ) : (
                            "—"
                          )}
                        </td>
                      </>
                    ) : null}
                    <td className="num px-4 py-3 text-right text-ink-dim">
                      {Math.round(row.expected_total).toLocaleString("en-GB")}
                    </td>
                    <td className="num px-4 py-3 text-right text-ink-dim">
                      {Math.round(row.p_win * 100)}%
                    </td>
                    <td className="px-4 py-3 text-right">
                      <Trend
                        rank={row.manager.rank}
                        lastRank={row.manager.last_rank}
                      />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>

      {/* Mobile: a card list, your chance in every card. Once we know who you
          are, the top three and your neighbours show; the rest fold in place. */}
      <ul className="space-y-2 md:hidden">
        {boardSegments(board.rows.length, yourIndex).map((segment) => {
          const rows = board.rows.slice(segment.start, segment.end);
          if (segment.kind === "shown") {
            return rows.map((row, offset) => mobileCard(row, segment.start + offset));
          }
          const count = segment.end - segment.start;
          return (
            <li key={`fold-${segment.start}`}>
              <details className="group">
                <summary className="flex min-h-[44px] cursor-pointer list-none items-center justify-center gap-2 rounded-[8px] border border-dashed border-border px-4 py-2 text-sm text-ink-dim hover:text-ink [&::-webkit-details-marker]:hidden">
                  <span className="group-open:hidden">
                    Show <span className="num">{count}</span> more ·{" "}
                    {ordinal(segment.start + 1)} to {ordinal(segment.end)}
                  </span>
                  <span className="hidden group-open:inline">
                    Hide {ordinal(segment.start + 1)} to {ordinal(segment.end)}
                  </span>
                </summary>
                <ul className="mt-2 space-y-2">
                  {rows.map((row, offset) => mobileCard(row, segment.start + offset))}
                </ul>
              </details>
            </li>
          );
        })}
      </ul>

      <p className="mt-3 max-w-3xl text-xs leading-relaxed text-ink-faint">
        Chance to win is each manager&apos;s chance of finishing top after the remaining
        gameweeks, simulated from their actual squad, chips left and transfer habits —
        not from today&apos;s position alone. Projected is the average simulated final
        total. A manager a point behind can be the favourite when their squad projects
        to score more each week, and a leader on a weaker squad can be an outsider.
      </p>
    </>
  );
}

/** Movement always carries an arrow and a word, never colour alone. */
function Trend({ rank, lastRank }: { rank: number | null; lastRank: number | null }) {
  if (rank === null || lastRank === null || rank === lastRank) {
    return (
      <span className="text-ink-faint">
        <span aria-hidden="true">–</span>
        <span className="sr-only">no change</span>
      </span>
    );
  }
  const up = rank < lastRank;
  const places = Math.abs(rank - lastRank);
  return (
    <span className={up ? "text-you" : "text-rival"}>
      <span aria-hidden="true">{up ? "▲" : "▼"}</span>
      <span className="num ml-1">{places}</span>
      <span className="sr-only">
        {up ? "up" : "down"} {places} place{places === 1 ? "" : "s"} from{" "}
        {ordinal(lastRank)}
      </span>
    </span>
  );
}

/**
 * The head-to-head percentage: a link into the rival's dossier when there is
 * one to open, plain text when there is not.
 */
function ProbabilityCell({
  href,
  p,
  children,
}: {
  href: string | null;
  p: number;
  children: React.ReactNode;
}) {
  const tone = p >= 0.6 ? "text-you" : p <= 0.25 ? "text-rival" : "text-ink";
  if (!href) {
    return <span className={cx("font-semibold", tone)}>{children}</span>;
  }
  return (
    <Link
      prefetch={false}
      href={href}
      className={cx("font-semibold underline-offset-4 hover:underline", tone)}
    >
      {children}
    </Link>
  );
}
