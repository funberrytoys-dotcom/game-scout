import { EmptyState } from "@/components/empty-state";
import { fmtDate, fmtNum, fmtPrice } from "@/lib/format";
import { db } from "@/lib/supabase/server";
import type { GameRow } from "@/lib/types";

export const dynamic = "force-dynamic";

export default async function GamesPage({
  searchParams,
}: {
  searchParams: Promise<{ all?: string }>;
}) {
  const { all } = await searchParams;
  const onlyAnomalies = all !== "1";

  const { data: dateData } = await db()
    .from("game_signals")
    .select("date")
    .order("date", { ascending: false })
    .limit(1);

  const date = dateData?.[0]?.date as string | undefined;
  if (!date) {
    return (
      <EmptyState
        title="Сигналов по играм пока нет."
        hint="Запусти стадии steam и signals — нужны минимум два дня снимков."
      />
    );
  }

  let query = db()
    .from("v_fast_growing_games")
    .select("*")
    .eq("date", date)
    .order("velocity_7d", { ascending: false, nullsFirst: false })
    .limit(100);

  if (onlyAnomalies) query = query.eq("is_anomaly", true);

  const { data } = await query;
  const rows = (data ?? []) as GameRow[];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h1 className="text-2xl font-semibold tracking-tight">
          {onlyAnomalies ? "Аномалии роста" : "Все отслеживаемые игры"}
        </h1>
        <div className="flex items-center gap-3 text-sm">
          <a
            href={onlyAnomalies ? "/games?all=1" : "/games"}
            className="text-[var(--color-ink-2)] hover:text-[var(--color-ink)] hover:underline"
          >
            {onlyAnomalies ? "показать все" : "только аномалии"}
          </a>
          <span className="text-[var(--color-muted)]">{fmtDate(date)}</span>
        </div>
      </div>

      {rows.length === 0 ? (
        <EmptyState
          title="Сегодня аномалий нет."
          hint="Маленькая игра с резким ростом — редкое событие. Пустой список это нормально."
        />
      ) : (
        <div className="overflow-x-auto rounded-xl border border-[var(--color-hairline)] bg-[var(--color-surface)]">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-[var(--color-grid)] text-left text-[11px] uppercase tracking-wide text-[var(--color-muted)]">
                <th className="px-4 py-3 font-normal">Игра</th>
                <th className="px-4 py-3 text-right font-normal">Отзывов</th>
                <th className="px-4 py-3 text-right font-normal">В день (7д)</th>
                <th className="px-4 py-3 text-right font-normal">Ускорение</th>
                <th className="px-4 py-3 text-right font-normal">Позитив</th>
                <th className="px-4 py-3 text-right font-normal">Дней с релиза</th>
                <th className="px-4 py-3 text-right font-normal">Цена</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr
                  key={row.game_id}
                  className="border-b border-[var(--color-grid)] last:border-0 hover:bg-white/[0.02]"
                >
                  <td className="px-4 py-2.5">
                    <a
                      href={row.url ?? `https://store.steampowered.com/app/${row.steam_appid}/`}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="hover:underline"
                    >
                      {row.name}
                    </a>
                    {row.anomaly_reason && (
                      <p className="text-xs text-[var(--color-muted)]">{row.anomaly_reason}</p>
                    )}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular">
                    {fmtNum(row.reviews_total)}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular">
                    {fmtNum(row.velocity_7d, 0)}
                  </td>
                  <td
                    className="px-4 py-2.5 text-right tabular"
                    style={{
                      color:
                        row.acceleration && row.acceleration > 0
                          ? "var(--color-good)"
                          : "var(--color-ink-2)",
                    }}
                  >
                    {row.acceleration === null
                      ? "—"
                      : `${row.acceleration > 0 ? "+" : ""}${Math.round(row.acceleration * 100)}%`}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular text-[var(--color-ink-2)]">
                    {row.positive_percent === null ? "—" : `${row.positive_percent}%`}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular text-[var(--color-ink-2)]">
                    {fmtNum(row.days_since_release)}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular text-[var(--color-ink-2)]">
                    {fmtPrice(row.price_cents)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <p className="text-xs text-[var(--color-muted)]">
        Скорость набора отзывов — запаздывающий индикатор: когда игра делает
        +700 в день, её увидели все. Ищи маленькие с высоким ускорением.
      </p>
    </div>
  );
}
