import Link from "next/link";

import { InsignificantWarning, StatusBadge } from "@/components/badges";
import { EmptyState } from "@/components/empty-state";
import { Sparkline } from "@/components/sparkline";
import { fmtDelta, fmtNum, fmtPercent } from "@/lib/format";
import { db } from "@/lib/supabase/server";
import type { MechanicBoardRow, MechanicHistoryRow } from "@/lib/types";

export const dynamic = "force-dynamic";

const HISTORY_DAYS = 30;

export default async function MechanicsPage() {
  const { data: boardData } = await db()
    .from("v_mechanic_board")
    .select("*")
    .order("trend_score", { ascending: false, nullsFirst: false })
    .limit(200);

  const board = (boardData ?? []) as MechanicBoardRow[];

  if (board.length === 0) {
    return (
      <EmptyState
        title="Механик пока нет."
        hint="Стадия mechanic_scores ещё не отработала или таксономия не синхронизирована."
      />
    );
  }

  // Одним запросом тянем историю для всех спарклайнов сразу,
  // чтобы не делать N+1 на каждую строку таблицы.
  const since = new Date();
  since.setDate(since.getDate() - HISTORY_DAYS);
  const { data: historyData } = await db()
    .from("v_mechanic_history")
    .select("slug,date,trend_score")
    .gte("date", since.toISOString().slice(0, 10))
    .order("date", { ascending: true });

  const history = new Map<string, (number | null)[]>();
  for (const row of (historyData ?? []) as MechanicHistoryRow[]) {
    const list = history.get(row.slug) ?? [];
    list.push(row.trend_score);
    history.set(row.slug, list);
  }

  return (
    <div className="space-y-5">
      <div className="flex items-baseline justify-between">
        <h1 className="text-2xl font-semibold tracking-tight">Механики</h1>
        <p className="text-sm text-[var(--color-muted)]">
          {board.length} записей · история за {HISTORY_DAYS} дней
        </p>
      </div>

      <div className="overflow-x-auto rounded-xl border border-[var(--color-hairline)] bg-[var(--color-surface)]">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-[var(--color-grid)] text-left text-[11px] uppercase tracking-wide text-[var(--color-muted)]">
              <th className="px-4 py-3 font-normal">Механика</th>
              <th className="px-4 py-3 font-normal">Статус</th>
              <th className="px-4 py-3 text-right font-normal">Score</th>
              <th className="px-4 py-3 text-right font-normal">Δ 7д</th>
              <th className="px-4 py-3 font-normal">30 дней</th>
              <th className="px-4 py-3 text-right font-normal">Reddit</th>
              <th className="px-4 py-3 text-right font-normal">Спрос</th>
              <th className="px-4 py-3 text-right font-normal">Игр</th>
              <th className="px-4 py-3 text-right font-normal">Насыщ.</th>
            </tr>
          </thead>
          <tbody>
            {board.map((row) => (
              <tr
                key={row.taxonomy_id}
                className="border-b border-[var(--color-grid)] last:border-0 hover:bg-white/[0.02]"
              >
                <td className="px-4 py-2.5">
                  <Link href={`/mechanics/${row.slug}`} className="hover:underline">
                    {row.label}
                  </Link>
                  {!row.is_significant && (
                    <span className="ml-2">
                      <InsignificantWarning />
                    </span>
                  )}
                </td>
                <td className="px-4 py-2.5">
                  <StatusBadge status={row.status} />
                </td>
                <td className="px-4 py-2.5 text-right tabular">
                  {fmtNum(row.trend_score, 1)}
                </td>
                <td
                  className="px-4 py-2.5 text-right tabular"
                  style={{
                    color:
                      row.trend_delta_7d === null
                        ? "var(--color-muted)"
                        : row.trend_delta_7d > 0
                          ? "var(--color-good)"
                          : "var(--color-ink-2)",
                  }}
                >
                  {fmtDelta(row.trend_delta_7d)}
                </td>
                <td className="px-4 py-2.5">
                  <Sparkline
                    values={history.get(row.slug) ?? []}
                    label={`${row.label}: Trend Score за ${HISTORY_DAYS} дней`}
                  />
                </td>
                <td className="px-4 py-2.5 text-right tabular text-[var(--color-ink-2)]">
                  {fmtNum(row.reddit_mentions)}
                </td>
                <td className="px-4 py-2.5 text-right tabular text-[var(--color-ink-2)]">
                  {fmtNum(row.reddit_demand_n)}
                </td>
                <td className="px-4 py-2.5 text-right tabular text-[var(--color-ink-2)]">
                  {fmtNum(row.steam_games_n)}
                </td>
                <td className="px-4 py-2.5 text-right tabular text-[var(--color-ink-2)]">
                  {fmtPercent(row.saturation)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <p className="text-xs text-[var(--color-muted)]">
        «Насыщ.» — насколько ниша забита: сколько игр вышло за 90 дней и
        насколько успешно. Растущий спрос при высокой насыщенности — не
        возможность, а толпа.
      </p>
    </div>
  );
}
