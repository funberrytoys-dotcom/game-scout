import Link from "next/link";
import { notFound } from "next/navigation";

import { DecisionBadge, ScoreTile, StatusBadge } from "@/components/badges";
import { DecisionButtons } from "@/components/decision-buttons";
import { fmtDate, prototypeRange } from "@/lib/format";
import { db } from "@/lib/supabase/server";
import type { CloneConcept, RadarRow } from "@/lib/types";

export const dynamic = "force-dynamic";

export default async function OpportunityPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const numericId = Number(id);
  if (!Number.isInteger(numericId)) notFound();

  const { data } = await db()
    .from("v_daily_radar")
    .select("*")
    .eq("id", numericId)
    .limit(1);

  const row = (data?.[0] ?? null) as RadarRow | null;
  if (!row) notFound();

  const concepts = (row.concepts ?? []) as CloneConcept[];

  return (
    <div className="space-y-6">
      <div>
        <Link href="/" className="text-xs text-[var(--color-muted)] hover:text-[var(--color-ink)]">
          ← Радар
        </Link>
        <div className="mt-2 flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">{row.title}</h1>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <StatusBadge status={row.mechanic_status} />
              {row.taxonomy_label && (
                <Link
                  href={`/mechanics/${row.taxonomy_slug}`}
                  className="text-xs text-[var(--color-ink-2)] hover:underline"
                >
                  {row.taxonomy_label}
                </Link>
              )}
              <span className="text-xs text-[var(--color-muted)]">{fmtDate(row.date)}</span>
            </div>
          </div>
          <DecisionBadge
            decision={row.user_decision ?? row.suggested_decision}
            muted={!row.user_decision}
          />
        </div>
      </div>

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-6">
        <ScoreTile label="Opportunity" value={row.opportunity_score} />
        <ScoreTile label="Trend" value={row.trend_score} />
        <ScoreTile label="Demand" value={row.demand_score} />
        <ScoreTile label="Build" value={row.buildability_score} />
        <ScoreTile label="Clone" value={row.clone_score} />
        <ScoreTile label="Ниша" value={row.competition_score} />
      </div>

      <section className="rounded-xl border border-[var(--color-hairline)] bg-[var(--color-surface)] p-5">
        <h2 className="text-sm font-semibold">Почему это важно сейчас</h2>
        <p className="mt-2 text-sm leading-relaxed text-[var(--color-ink-2)]">
          {row.reasoning}
        </p>
      </section>

      {(row.core_loop || row.abstract_pattern) && (
        <section className="rounded-xl border border-[var(--color-hairline)] bg-[var(--color-surface)] p-5">
          <h2 className="text-sm font-semibold">Clone Hunter</h2>
          {row.core_loop && (
            <p className="mt-3 text-sm">
              <span className="text-[var(--color-muted)]">Core loop: </span>
              <span className="font-mono text-[13px]">{row.core_loop}</span>
            </p>
          )}
          {row.abstract_pattern && (
            <p className="mt-2 text-sm">
              <span className="text-[var(--color-muted)]">Паттерн без оболочки: </span>
              <span className="font-mono text-[13px]">{row.abstract_pattern}</span>
            </p>
          )}
          <p className="mt-2 text-sm">
            <span className="text-[var(--color-muted)]">Прототип: </span>
            {prototypeRange(row.prototype_days_min, row.prototype_days_max)}
          </p>
        </section>
      )}

      {concepts.length > 0 && (
        <section>
          <h2 className="mb-3 text-sm font-semibold">Оригинальные концепции</h2>
          <ul className="grid gap-3 sm:grid-cols-2">
            {concepts.map((concept, index) => (
              <li
                key={`${concept.title}-${index}`}
                className="rounded-lg border border-[var(--color-hairline)] bg-[var(--color-surface)] p-4"
              >
                <p className="font-medium">{concept.title}</p>
                <p className="mt-1.5 text-sm text-[var(--color-ink-2)]">{concept.pitch}</p>
                <p className="mt-2 text-xs text-[var(--color-muted)]">
                  Чем отличается: {concept.why_different}
                </p>
                <p className="mt-1 text-xs text-[var(--color-muted)]">
                  Прототип: {concept.prototype_days}
                </p>
              </li>
            ))}
          </ul>
        </section>
      )}

      <DecisionButtons
        opportunityId={row.id}
        current={row.user_decision}
        note={row.user_note}
      />

      {row.evidence && Object.keys(row.evidence).length > 0 && (
        <details className="rounded-xl border border-[var(--color-hairline)] bg-[var(--color-surface)] p-5">
          <summary className="cursor-pointer text-sm font-semibold">
            Сырые данные, на которых построен вывод
          </summary>
          <pre className="mt-3 overflow-x-auto text-xs text-[var(--color-ink-2)]">
            {JSON.stringify(row.evidence, null, 2)}
          </pre>
        </details>
      )}
    </div>
  );
}
