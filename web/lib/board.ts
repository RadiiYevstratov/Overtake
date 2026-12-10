/**
 * Which rows of the league board a phone shows straight away.
 *
 * On a phone the board is one card per manager, so a 23-manager league is 23
 * cards before anything else. Once we know who "you" are, the rows that matter
 * are the top of the table (the title race) and the managers either side of
 * you (who you can catch, and who can catch you). Everything else folds into a
 * "show more" run in its own place, so the order of the table never changes.
 */

export type BoardSegment = {
  /** "shown" rows render as cards; "hidden" ones fold behind a "show more". */
  kind: "shown" | "hidden";
  /** Index of the first row in the segment. */
  start: number;
  /** Index one past the last row in the segment. */
  end: number;
};

export function boardSegments(
  total: number,
  youIndex: number,
  { top = 3, around = 3, minHidden = 2 }: { top?: number; around?: number; minHidden?: number } = {},
): BoardSegment[] {
  if (total <= 0) return [];
  // Without a viewpoint there is no "near you": the whole table is the content.
  if (youIndex < 0 || youIndex >= total) return [{ kind: "shown", start: 0, end: total }];

  const keep = (index: number) =>
    index < top || (index >= youIndex - around && index <= youIndex + around);

  const runs: BoardSegment[] = [];
  for (let index = 0; index < total; index += 1) {
    const kind = keep(index) ? "shown" : "hidden";
    const last = runs.at(-1);
    if (last && last.kind === kind) last.end = index + 1;
    else runs.push({ kind, start: index, end: index + 1 });
  }

  // A "show 1 more" button takes as much room as the row it hides, so a run
  // that short is simply shown — and then joins the rows around it.
  const merged: BoardSegment[] = [];
  for (const run of runs) {
    const kind = run.kind === "hidden" && run.end - run.start < minHidden ? "shown" : run.kind;
    const last = merged.at(-1);
    if (last && last.kind === kind) last.end = run.end;
    else merged.push({ ...run, kind });
  }
  return merged;
}
