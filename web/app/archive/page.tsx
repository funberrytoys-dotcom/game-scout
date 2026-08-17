import Link from "next/link";

import { DecisionBadge } from "@/components/badges";
import { EmptyState } from "@/components/empty-state";
import { fmtDate, fmtNum } from "@/lib/format";
import { db } from "@/lib/supabase/server";
import type { PipelineRunRow, PredictionRow, RadarRow } from "@/lib/types";

export const dynamic = "force-dynamic";

const OUTCOME_STYLE: Record<string, { label: string; color: string }> = {
  pending: { label: "ждёт", color: "var(--color-muted)" },
  correct: { label: "подтвердился", color: "var(--color-good)" },
  wrong: { label: "не подтвердился", color: "var(--color-critical)" },
  unresolvable: { label: "не проверить", color: "var(--color-warning)" },
};

export default async function ArchivePage() {
  const [{ data: oppData }, { data: predData }, { data: runData }] = await Promise.all([
    db()
      .from("v_daily_radar")
      .select("id,date,rank,title,opportunity_score,suggested_decision,user_decision")
      .order("date", { ascending: false })
      .limit(60),
    db()
      .from("v_prediction_scorecard")
      .select("*")
      .order("resolve_on", { ascending: false })
      .limit(40),
    db()
      .from("pipeline_runs")
      .select("id,started_at,finished_at,status,llm_cost_usd,error,stage_stats")
      .order("started_at", { ascending: false })
      .limit(10),
  ]);

  const opportunities = (oppData ?? []) as RadarRow[];
  const predictions = (predData ?? []) as PredictionRow[];
  const runs = (runData ?? []) as PipelineRunRow[];

  const byDate = new Map<string, RadarRow[]>();
  for (const row of opportunities) {
    byDate.set(row.date, [...(byDate.get(row.date) ?? []), row]);
  }

  const resolved = predictions.filter((p) => p.outcome !== "pending");
  const correct = resolved.filter((p) => p.outcome === "correct").length;

  return (
    <div className="space-y-8">
      <h1 className="text-2xl font-semibold tracking-tight">Архив</h1>

      <section>
        <div className="mb-3 flex items-baseline justify-between">
          <h2 className="text-sm font-semibold">Прогнозы</h2>
          {resolved.length > 0 && (
            <p className="text-xs text-[var(--color-muted)]">
              подтвердилось {correct} из {resolved.length}
            </p>
          )}
        </div>

        {predictions.length === 0 ? (
          <EmptyState
            title="Прогнозов пока нет."
            hint="Прогноз должен фиксировать ВНЕШНЕЕ проверяемое событие, а не собственный будущий балл — иначе это самопроверка, а не валидация."
          />
        ) : (
          <ul className="divide-y divide-[var(--color-grid)] rounded-xl border border-[var(--color-hairline)] bg-[var(--color-surface)]">
            {predictions.map((row) => {
              const style = OUTCOME_STYLE[row.outcome] ?? OUTCOME_STYLE.pending;
              return (
                <li key={row.id} className="px-4 py-3">
                  <div className="flex flex-wrap items-baseline justify-between gap-2">
                    <Link
                      href={`/mechanics/${row.slug}`}
                      className="text-sm hover:underline"
                    >
                      {row.label}
                    </Link>
                    <span className="text-xs" style={{ color: style.color }}>
                      ● {style.label}
                    </span>
                  </div>
                  <p className="mt-1 text-sm text-[var(--color-ink-2)]">{row.claim}</p>
                  <p className="mt-1 text-xs text-[var(--color-muted)]">
                    поставлен {row.made_on} · проверка {row.resolve_on} ·{" "}
                    {row.horizon_days} дней
                  </p>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section>
        <h2 className="mb-3 text-sm font-semibold">Прошлые радары</h2>
        {byDate.size === 0 ? (
          <EmptyState title="Архив пуст." />
        ) : (
          <div className="space-y-4">
            {[...byDate.entries()].map(([date, rows]) => (
              <div
                key={date}
                className="rounded-xl border border-[var(--color-hairline)] bg-[var(--color-surface)] p-4"
              >
                <p className="text-xs text-[var(--color-muted)]">{fmtDate(date)}</p>
                <ul className="mt-2 space-y-1.5">
                  {rows.map((row) => (
                    <li key={row.id} className="flex items-center justify-between gap-3">
                      <Link
                        href={`/opportunity/${row.id}`}
                        className="text-sm hover:underline"
                      >
                        {row.title}
                      </Link>
                      <span className="flex items-center gap-3">
                        <DecisionBadge
                          decision={row.user_decision ?? row.suggested_decision}
                          muted={!row.user_decision}
                        />
                        <span className="tabular text-sm">{row.opportunity_score}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        )}
      </section>

      <section>
        <h2 className="mb-3 text-sm font-semibold">Последние прогоны</h2>
        {runs.length === 0 ? (
          <EmptyState title="Пайплайн ещё не запускался." />
        ) : (
          <ul className="divide-y divide-[var(--color-grid)] rounded-xl border border-[var(--color-hairline)] bg-[var(--color-surface)] text-sm">
            {runs.map((run) => (
              <li key={run.id} className="flex items-center justify-between px-4 py-2.5">
                <span className="text-[var(--color-ink-2)]">
                  {new Date(run.started_at).toLocaleString("ru-RU")}
                </span>
                <span className="flex items-center gap-4">
                  {run.llm_cost_usd !== null && (
                    <span className="tabular text-xs text-[var(--color-muted)]">
                      ${fmtNum(run.llm_cost_usd, 2)}
                    </span>
                  )}
                  <span
                    className="text-xs"
                    style={{
                      color:
                        run.status === "ok"
                          ? "var(--color-good)"
                          : run.status === "failed"
                            ? "var(--color-critical)"
                            : "var(--color-muted)",
                    }}
                    title={run.error ?? undefined}
                  >
                    ● {run.status}
                  </span>
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
