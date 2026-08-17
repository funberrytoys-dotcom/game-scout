import Link from "next/link";
import { notFound } from "next/navigation";

import { InsignificantWarning, ScoreTile, StatusBadge } from "@/components/badges";
import { ScoreChart } from "@/components/score-chart";
import { fmtNum, fmtPercent } from "@/lib/format";
import { db } from "@/lib/supabase/server";
import type { MechanicHistoryRow, RadarRow } from "@/lib/types";

export const dynamic = "force-dynamic";

export default async function MechanicPage({
  params,
}: {
  params: Promise<{ slug: string }>;
}) {
  const { slug } = await params;

  const { data: historyData } = await db()
    .from("v_mechanic_history")
    .select("*")
    .eq("slug", slug)
    .order("date", { ascending: true })
    .limit(365);

  const history = (historyData ?? []) as MechanicHistoryRow[];
  if (history.length === 0) notFound();

  const latest = history[history.length - 1];

  const { data: oppData } = await db()
    .from("v_daily_radar")
    .select("id,date,title,opportunity_score,suggested_decision,user_decision")
    .eq("taxonomy_slug", slug)
    .order("date", { ascending: false })
    .limit(10);

  const opportunities = (oppData ?? []) as Pick<
    RadarRow,
    "id" | "date" | "title" | "opportunity_score" | "suggested_decision" | "user_decision"
  >[];

  return (
    <div className="space-y-6">
      <div>
        <Link
          href="/mechanics"
          className="text-xs text-[var(--color-muted)] hover:text-[var(--color-ink)]"
        >
          ← Механики
        </Link>
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight">{latest.label}</h1>
          <StatusBadge status={latest.status} />
          {!latest.is_significant && <InsignificantWarning />}
        </div>
        <p className="mt-1 font-mono text-xs text-[var(--color-muted)]">{slug}</p>
      </div>

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
        <ScoreTile label="Trend Score" value={fmtNum(latest.trend_score, 1)} />
        <ScoreTile label="Steam" value={fmtPercent(latest.steam_score)} />
        <ScoreTile label="Reddit" value={fmtPercent(latest.reddit_score)} />
        <ScoreTile label="Ниша свободна" value={fmtPercent(latest.competition_score)} />
        <ScoreTile label="Дней истории" value={history.length} />
      </div>

      <section className="rounded-xl border border-[var(--color-hairline)] bg-[var(--color-surface)] p-5">
        <h2 className="mb-4 text-sm font-semibold">История Trend Score</h2>
        <ScoreChart
          points={history.map((row) => ({ date: row.date, value: row.trend_score }))}
          seriesName="Trend Score"
        />
      </section>

      <section className="rounded-xl border border-[var(--color-hairline)] bg-[var(--color-surface)] p-5">
        <h2 className="mb-4 text-sm font-semibold">Упоминания на Reddit</h2>
        <ScoreChart
          points={history.map((row) => ({ date: row.date, value: row.reddit_mentions }))}
          seriesName="Упоминаний"
          color="var(--color-s2)"
          yMax={Math.max(10, ...history.map((row) => row.reddit_mentions ?? 0))}
        />
      </section>

      {opportunities.length > 0 && (
        <section>
          <h2 className="mb-3 text-sm font-semibold">Попадания в радар</h2>
          <ul className="divide-y divide-[var(--color-grid)] rounded-xl border border-[var(--color-hairline)] bg-[var(--color-surface)]">
            {opportunities.map((row) => (
              <li key={row.id} className="flex items-center justify-between px-4 py-3">
                <div>
                  <Link href={`/opportunity/${row.id}`} className="text-sm hover:underline">
                    {row.title}
                  </Link>
                  <p className="text-xs text-[var(--color-muted)]">{row.date}</p>
                </div>
                <span className="tabular text-sm">{row.opportunity_score}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
