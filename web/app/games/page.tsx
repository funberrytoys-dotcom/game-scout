import Link from "next/link";

import { GameCard } from "@/components/game-card";
import { EmptyState } from "@/components/empty-state";
import { fmtDate } from "@/lib/format";
import { db } from "@/lib/supabase/server";
import type { GameRow } from "@/lib/types";

export const dynamic = "force-dynamic";

/**
 * Дашборд игр.
 *
 * Три вопроса, на которые отвечает страница, в порядке важности для того,
 * кто делает прототипы в одиночку: это просто? это потянет один человек?
 * это растёт? Сортировка по умолчанию — по итоговому баллу, а не по
 * скорости: скорость запаздывает, и топ по ней это вчерашние новости.
 */

const SORTS = {
  solo: { column: "solo_score", label: "по соло-баллу" },
  trend: { column: "velocity_pct", label: "по тренду" },
  fresh: { column: "days_since_release", label: "по свежести", asc: true },
} as const;

type SortKey = keyof typeof SORTS;

function Tab({
  href,
  active,
  children,
}: {
  href: string;
  active: boolean;
  children: React.ReactNode;
}) {
  return (
    <Link
      href={href}
      className={
        active
          ? "rounded-full bg-[var(--color-surface)] px-3 py-1 text-xs text-[var(--color-ink)]"
          : "rounded-full px-3 py-1 text-xs text-[var(--color-muted)] hover:text-[var(--color-ink-2)]"
      }
    >
      {children}
    </Link>
  );
}

export default async function GamesPage({
  searchParams,
}: {
  searchParams: Promise<{ all?: string; sort?: string }>;
}) {
  const { all, sort } = await searchParams;
  const onlyAnomalies = all !== "1";
  const sortKey: SortKey = sort && sort in SORTS ? (sort as SortKey) : "solo";
  const order = SORTS[sortKey];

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

  // Сортировка по колонке, которой может ещё не быть: миграции применяются
  // руками, и до 0005 вьюха не знает про solo_score. Тогда падать нельзя —
  // пустой экран выглядел бы как «данных нет», хотя данные есть.
  async function fetchBy(column: string, ascending: boolean) {
    let q = db()
      .from("v_fast_growing_games")
      .select("*")
      .eq("date", date)
      .order(column, { ascending, nullsFirst: false })
      .limit(120);
    if (onlyAnomalies) q = q.eq("is_anomaly", true);
    return q;
  }

  let { data, error } = await fetchBy(
    order.column,
    "asc" in order ? order.asc : false,
  );
  if (error) {
    ({ data } = await fetchBy("velocity_7d", false));
  }
  const rows = (data ?? []) as GameRow[];

  const anomalies = rows.filter((r) => r.is_anomaly).length;
  const buildable = rows.filter((r) => (r.solo_score ?? 0) >= 60).length;
  const withAi = rows.filter((r) => r.ai_disclosure).length;

  const base = onlyAnomalies ? "/games" : "/games?all=1";
  const sep = onlyAnomalies ? "?" : "&";

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">
            {onlyAnomalies ? "Аномалии роста" : "Все отслеживаемые игры"}
          </h1>
          <p className="mt-1 text-sm text-[var(--color-muted)]">
            {rows.length} игр · {anomalies} аномалий · {buildable} с баллом 60+ ·{" "}
            {withAi} с раскрытием ИИ · {fmtDate(date)}
          </p>
        </div>

        <nav className="flex items-center gap-1">
          <Tab href="/games" active={onlyAnomalies}>
            только аномалии
          </Tab>
          <Tab href="/games?all=1" active={!onlyAnomalies}>
            все
          </Tab>
          <span className="mx-1 text-[var(--color-grid)]">|</span>
          {(Object.keys(SORTS) as SortKey[]).map((key) => (
            <Tab
              key={key}
              href={`${base}${sep}sort=${key}`}
              active={sortKey === key}
            >
              {SORTS[key].label}
            </Tab>
          ))}
        </nav>
      </header>

      {rows.length === 0 ? (
        <EmptyState
          title="Ни одна игра не прошла фильтры."
          hint="Тихий день — это валидный ответ. Посмотри все отслеживаемые игры или вернись завтра."
        />
      ) : (
        <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {rows.map((row) => (
            <li key={row.game_id}>
              <GameCard row={row} />
            </li>
          ))}
        </ul>
      )}

      <p className="text-xs leading-relaxed text-[var(--color-muted)]">
        Балл считается без модели: простота — из <span className="text-[var(--color-ink-2)]">build_prior</span>{" "}
        механик справочника, соло-пригодность — из тегов Steam, тренд — из
        перцентиля скорости и ускорения. Это оценка по косвенным признакам,
        доступная сразу по всем играм. Разбор Clone Hunter точнее, но идёт
        только по верхушке и стоит денег.
      </p>
    </div>
  );
}
