import { ImageResponse } from "next/og";

import { serverFetchOptional, serverFetchOrNull } from "@/lib/api";
import { serverFetchPublic } from "@/lib/public-api";
import { managerCount } from "@/lib/format";
import type { LeagueBoard, SeasonMeta } from "@/lib/types";

export const alt = "Overtake: your chances against every rival in the league";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

/**
 * The league odds card — half of the growth loop.
 *
 * It carries the rivals' real team names on purpose: the shared artefact is a
 * claim about the recipient, in a group where they have standing to defend.
 * That is what makes it get opened, and it has to look good enough to post
 * without embarrassment. That is a design requirement, not a nice-to-have.
 */
export default async function LeagueOgImage({
  params,
}: {
  params: Promise<{ leagueId: string }>;
}) {
  // Next 15 hands params over as a promise. Reading it synchronously gave
  // undefined, so every card fetched /leagues/undefined, found nothing and
  // fell through to the fallback — which then crashed. Hence a hard 502
  // rather than a generic card.
  const { leagueId } = await params;

  // A share image always renders: any failure falls back to the generic card.
  const board = await serverFetchOptional(() =>
    serverFetchOrNull<LeagueBoard>(`/leagues/${leagueId}`),
  );

  if (!board) {
    const meta = await serverFetchOptional(() =>
      serverFetchPublic<SeasonMeta>("/meta/season", { revalidate: 1800 }),
    );
    return new ImageResponse(<Fallback managers={managerCount(meta?.fpl_managers)} />, size);
  }

  const rows = board.rows.slice(0, 6);

  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          flexDirection: "column",
          background: "#0B0F14",
          color: "#E8EDF4",
          padding: "56px 64px",
          fontFamily: "sans-serif",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
          <div style={{ fontSize: 26, fontWeight: 800, letterSpacing: -0.5 }}>
            OVERTAKE
          </div>
          <div style={{ fontSize: 22, color: "#7C8CA1" }}>
            {`Gameweek ${board.gameweek} standings`}
          </div>
        </div>

        <div
          style={{
            // An explicit height and alignment: as a flex box with
            // overflow hidden the title got half a line box and the name was
            // sliced through the middle.
            display: "flex",
            alignItems: "center",
            height: 64,
            fontSize: 48,
            fontWeight: 800,
            marginTop: 10,
            letterSpacing: -1.5,
            maxWidth: 1050,
            whiteSpace: "nowrap",
            overflow: "hidden",
          }}
        >
          {board.league.name}
        </div>

        <div style={{ display: "flex", flexDirection: "column", marginTop: 22, gap: 6 }}>
          {rows.map((row, index) => (
            <div
              key={row.manager.entry_id}
              style={{
                display: "flex",
                alignItems: "center",
                gap: 18,
                padding: "9px 18px",
                borderRadius: 8,
                background: row.is_you ? "#0F1F19" : "#121821",
                border: `1px solid ${row.is_you ? "#1D6F4E" : "#1C2531"}`,
              }}
            >
              <div style={{ display: "flex", width: 34, fontSize: 24, color: "#7C8CA1" }}>
                {index + 1}
              </div>
              <div
                style={{
                  display: "flex",
                  flex: 1,
                  fontSize: 27,
                  fontWeight: 600,
                  color: row.is_you ? "#3DDC97" : "#E8EDF4",
                  overflow: "hidden",
                }}
              >
                {row.manager.team_name}
              </div>
              <div style={{ display: "flex", justifyContent: "flex-end", fontSize: 24, color: "#93A1B4", width: 90 }}>
                {row.manager.total}
              </div>
              <div
                style={{
                  display: "flex",
                  justifyContent: "flex-end",
                  fontSize: 30,
                  fontWeight: 700,
                  width: 110,
                  color: row.odds_vs_you
                    ? row.odds_vs_you.p_above >= 0.5
                      ? "#3DDC97"
                      : "#FF6B6B"
                    : "#7C8CA1",
                }}
              >
                {row.odds_vs_you
                  ? `${Math.round(row.odds_vs_you.p_above * 100)}%`
                  : `${Math.round(row.p_win * 100)}%`}
              </div>
            </div>
          ))}
        </div>

        <div
          style={{
            display: "flex",
            marginTop: "auto",
            paddingTop: 20,
            fontSize: 20,
            color: "#7C8CA1",
          }}
        >
          {`${
            board.you
              ? "Probability you finish above each of them"
              : "Probability each of them wins the league"
          } · simulated ${board.provenance.n_sims.toLocaleString("en-GB")} seasons`}
        </div>
      </div>
    ),
    size,
  );
}

function Fallback({ managers }: { managers: string }) {
  return (
    <div
      style={{
        width: "100%",
        height: "100%",
        display: "flex",
        flexDirection: "column",
        justifyContent: "center",
        background: "#0B0F14",
        color: "#E8EDF4",
        padding: 64,
        fontFamily: "sans-serif",
      }}
    >
      <div style={{ fontSize: 26, fontWeight: 800 }}>OVERTAKE</div>
      <div style={{ fontSize: 58, fontWeight: 800, marginTop: 16, letterSpacing: -2 }}>
        {`Stop trying to beat ${managers} strangers.`}
      </div>
      <div style={{ fontSize: 34, marginTop: 12, color: "#3DDC97" }}>
        Start beating the eight people in your league.
      </div>
    </div>
  );
}
