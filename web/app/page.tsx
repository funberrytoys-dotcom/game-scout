import Link from "next/link";

import { DecisionBadge, ScoreTile, StatusBadge } from "@/components/badges";
import { EmptyState, QuietDay } from "@/components/empty-state";
import { fmtDate, prototypeRange } from "@/lib/format";
import { db, latestRadarDate } from "@/lib/supabase/server";
import type { RadarRow } from "@/lib/types";

// Приватный дашборд с ежедневно меняющимися данными — кэшировать нечего,
// а без кэша страница никогда не покажет вчерашний радар вместо сегодняшнего.
export const dynamic = "force-dynamic";

export default async function RadarPage() {
  const date = await latestRadarDate();

  if (!date) {
    return (
      <EmptyState
        title="Данных пока нет."
        hint="Примени миграции, синхронизируй таксономию и запусти первый прогон пайплайна."
      />
    );
  }

  const { data } = await db()
    .from("v_daily_radar")
    .select("*")
    .eq("date", date)
    .order("rank", { ascending: true });

  const rows = (data ?? []) as RadarRow[];

  return (
    <div className="space-y-6">
      <div className="flex items-baseline justify-between">
        <h1 className="text-2xl font-semibold tracking-tight">Game Radar</h1>
        <p className="text-sm text-[var(--color-muted)]">{fmtDate(date)}</p>
      </div>

      {rows.length === 0 ? (
        <QuietDay />
      ) : (
        <ul className="space-y-4">
          {rows.map((row) => (
            <li
              key={row.id}
              className="rounded-xl border border-[var(--color-hairline)] bg-[var(--color-surface)] p-5"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <Link
                    href={`/opportunity/${row.id}`}
                    className="text-lg font-semibold hover:underline"
                  >
                    {row.rank}. {row.title}
                  </Link>
                  <div className="mt-1.5 flex flex-wrap items-center gap-2">
                    <StatusBadge status={row.mechanic_status} />
                    {row.taxonomy_label && (
                      <Link
                        href={`/mechanics/${row.taxonomy_slug}`}
                        className="text-xs text-[var(--color-ink-2)] hover:text-[var(--color-ink)] hover:underline"
                      >
                        {row.taxonomy_label}
                      </Link>
                    )}
                  </div>
                </div>

                <div className="flex items-center gap-3">
                  <DecisionBadge
                    decision={row.user_decision ?? row.suggested_decision}
                    muted={!row.user_decision}
                  />
                  <div className="text-right">
                    <div className="text-[11px] uppercase tracking-wide text-[var(--color-muted)]">
                      Opportunity
                    </div>
                    <div className="text-2xl tabular">{row.opportunity_score}</div>
                  </div>
                </div>
              </div>

              <p className="mt-3 text-sm leading-relaxed text-[var(--color-ink-2)]">
                {row.reasoning}
              </p>

              {row.concept && (
                <p className="mt-3 text-sm">
                  <span className="text-[var(--color-muted)]">Концепция: </span>
                  <span className="font-medium">{row.concept}</span>
                  {row.concept_pitch && (
                    <span className="text-[var(--color-ink-2)]"> — {row.concept_pitch}</span>
                  )}
                </p>
              )}

              <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-5">
                <ScoreTile label="Trend" value={row.trend_score} />
                <ScoreTile label="Demand" value={row.demand_score} />
                <ScoreTile label="Build" value={row.buildability_score} />
                <ScoreTile label="Ниша" value={row.competition_score} />
                <ScoreTile
                  label="Прототип"
                  value={prototypeRange(row.prototype_days_min, row.prototype_days_max)}
                />
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
