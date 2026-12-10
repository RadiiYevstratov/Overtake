import { expect, test } from "@playwright/test";

import { boardSegments } from "@/lib/board";

const shown = (start: number, end: number) => ({ kind: "shown", start, end });
const hidden = (start: number, end: number) => ({ kind: "hidden", start, end });

test.describe("the phone's league board", () => {
  test("keeps the top three and three either side of you, folding the rest in place", () => {
    // 23 managers, you are 12th (index 11): 1st–3rd, 9th–15th, the rest folded.
    expect(boardSegments(23, 11)).toEqual([
      shown(0, 3),
      hidden(3, 8),
      shown(8, 15),
      hidden(15, 23),
    ]);
  });

  test("near the top, your neighbours and the title race are one run", () => {
    // You are 3rd: rows 1st–6th are all kept, so there is a single fold.
    expect(boardSegments(23, 2)).toEqual([shown(0, 6), hidden(6, 23)]);
  });

  test("at the bottom, nothing is folded below you", () => {
    expect(boardSegments(23, 22)).toEqual([shown(0, 3), hidden(3, 19), shown(19, 23)]);
  });

  test("a fold of a single row is not worth a button, so that row is shown", () => {
    // You are 8th: 1st–3rd and 5th–11th are kept; only 4th would fold.
    expect(boardSegments(12, 7)).toEqual([shown(0, 12)]);
  });

  test("a small league is never folded", () => {
    expect(boardSegments(6, 5)).toEqual([shown(0, 6)]);
  });

  test("without a viewpoint the whole table is shown", () => {
    expect(boardSegments(23, -1)).toEqual([shown(0, 23)]);
    expect(boardSegments(0, -1)).toEqual([]);
  });
});
