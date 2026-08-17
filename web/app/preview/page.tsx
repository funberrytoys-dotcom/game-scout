/**
 * Витрина интерфейса на выдуманных данных. В БД не ходит.
 *
 * Нужна, чтобы посмотреть и покрутить вёрстку до того, как появятся реальные
 * данные, и чтобы Claude Code мог проверять изменения UI без прогона
 * пайплайна. Удалить, когда система заработает на живых данных.
 */

import { DecisionBadge, InsignificantWarning, ScoreTile, StatusBadge } from "@/components/badges";
import { QuietDay } from "@/components/empty-state";
import { ScoreChart } from "@/components/score-chart";
import { Sparkline } from "@/components/sparkline";
import { fmtDelta, fmtNum, fmtPercent } from "@/lib/format";
import type { MechanicStatus } from "@/lib/types";

export const dynamic = "force-static";

const HISTORY = Array.from({ length: 30 }, (_, i) => {
  const day = new Date(Date.UTC(2026, 6, 19 + i));
  const base = 38 + i * 1.7;
  const wobble = [0, 3, -2, 5, -4, 1, 2][i % 7];
  return {
    date: day.toISOString().slice(0, 10),
    value: Math.round(Math.min(96, base + wobble)),
  };
});

const BOARD: {
  slug: string;
  label: string;
  status: MechanicStatus;
  score: number;
  delta: number;
  mentions: number;
  demand: number;
  games: number;
  saturation: number;
  significant: boolean;
  spark: number[];
}[] = [
  {
    slug: "creature-collecting", label: "Creature collecting", status: "hot",
    score: 88.4, delta: 9.2, mentions: 74, demand: 21, games: 4,
    saturation: 0.21, significant: true,
    spark: [41, 44, 43, 52, 58, 61, 67, 71, 74, 79, 83, 88],
  },
  {
    slug: "shift-job-horror", label: "Shift / Job horror", status: "strong",
    score: 79.1, delta: 4.4, mentions: 51, demand: 12, games: 6,
    saturation: 0.44, significant: true,
    spark: [55, 57, 61, 60, 64, 68, 66, 71, 73, 75, 77, 79],
  },
  {
    slug: "sorting-organizing", label: "Sorting / Organizing", status: "rising",
    score: 66.7, delta: 2.1, mentions: 33, demand: 9, games: 3,
    saturation: 0.33, significant: true,
    spark: [48, 50, 52, 51, 55, 57, 58, 60, 62, 63, 65, 67],
  },
  {
    slug: "merge", label: "Merge", status: "declining",
    score: 58.2, delta: -11.5, mentions: 46, demand: 4, games: 9,
    saturation: 0.78, significant: true,
    spark: [88, 86, 84, 79, 77, 72, 70, 68, 65, 62, 60, 58],
  },
  {
    slug: "photography", label: "Photography", status: "watch",
    score: 44.0, delta: 6.9, mentions: 8, demand: 3, games: 1,
    saturation: 0.12, significant: false,
    spark: [31, 33, 30, 36, 34, 38, 37, 40, 39, 42, 43, 44],
  },
];

export default function PreviewPage() {
  return (
    <div className="space-y-10">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Витрина интерфейса</h1>
        <p className="mt-1 text-sm text-[var(--color-muted)]">
          Выдуманные данные. Страница в БД не ходит — удали её, когда система
          заработает на живых данных.
        </p>
      </div>

      <section>
        <h2 className="mb-3 text-sm font-semibold">Карточка возможности</h2>
        <div className="rounded-xl border border-[var(--color-hairline)] bg-[var(--color-surface)] p-5">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <p className="text-lg font-semibold">1. Bug Collector</p>
              <div className="mt-1.5 flex flex-wrap items-center gap-2">
                <StatusBadge status="hot" />
                <span className="text-xs text-[var(--color-ink-2)]">Creature collecting</span>
              </div>
            </div>
            <div className="flex items-center gap-3">
              <DecisionBadge decision="prototype" />
              <div className="text-right">
                <div className="text-[11px] uppercase tracking-wide text-[var(--color-muted)]">
                  Opportunity
                </div>
                <div className="text-2xl tabular">91</div>
              </div>
            </div>
          </div>
          <p className="mt-3 text-sm leading-relaxed text-[var(--color-ink-2)]">
            Две небольшие игры про ловлю насекомых за 12 дней набрали 2 100 и
            1 640 отзывов при 94% позитива — это верхний процент когорты.
            Параллельно в r/CozyGamers и r/gamingsuggestions 21 пост с прямой
            формулировкой спроса на «collect bugs + build habitats», и ни одна
            из вышедших игр не даёт вторую половину. Ниша свободна: за 90 дней
            релизов с этим тегом всего четыре. Ядро — collect → upgrade →
            automate, без сервера и без ручных уровней.
          </p>
          <p className="mt-3 text-sm">
            <span className="text-[var(--color-muted)]">Концепция: </span>
            <span className="font-medium">Bug Hotel</span>
            <span className="text-[var(--color-ink-2)]">
              {" "}
              — постояльцы прилетают по сезонам, номера надо обустраивать под их
              требования.
            </span>
          </p>
          <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-5">
            <ScoreTile label="Trend" value={86} />
            <ScoreTile label="Demand" value={92} />
            <ScoreTile label="Build" value={89} />
            <ScoreTile label="Ниша" value={79} />
            <ScoreTile label="Прототип" value="2–4 дней" />
          </div>
        </div>
      </section>

      <section>
        <h2 className="mb-3 text-sm font-semibold">Доска механик</h2>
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
              {BOARD.map((row) => (
                <tr
                  key={row.slug}
                  className="border-b border-[var(--color-grid)] last:border-0"
                >
                  <td className="px-4 py-2.5">
                    {row.label}
                    {!row.significant && (
                      <span className="ml-2">
                        <InsignificantWarning />
                      </span>
                    )}
                  </td>
                  <td className="px-4 py-2.5">
                    <StatusBadge status={row.status} />
                  </td>
                  <td className="px-4 py-2.5 text-right tabular">
                    {fmtNum(row.score, 1)}
                  </td>
                  <td
                    className="px-4 py-2.5 text-right tabular"
                    style={{
                      color: row.delta > 0 ? "var(--color-good)" : "var(--color-ink-2)",
                    }}
                  >
                    {fmtDelta(row.delta)}
                  </td>
                  <td className="px-4 py-2.5">
                    <Sparkline values={row.spark} label={`${row.label}: 30 дней`} />
                  </td>
                  <td className="px-4 py-2.5 text-right tabular text-[var(--color-ink-2)]">
                    {fmtNum(row.mentions)}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular text-[var(--color-ink-2)]">
                    {fmtNum(row.demand)}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular text-[var(--color-ink-2)]">
                    {fmtNum(row.games)}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular text-[var(--color-ink-2)]">
                    {fmtPercent(row.saturation)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section>
        <h2 className="mb-3 text-sm font-semibold">История механики</h2>
        <div className="rounded-xl border border-[var(--color-hairline)] bg-[var(--color-surface)] p-5">
          <ScoreChart points={HISTORY} seriesName="Trend Score" />
        </div>
      </section>

      <section>
        <h2 className="mb-3 text-sm font-semibold">Тихий день</h2>
        <QuietDay note="Сильнее всех выглядел «analog horror» (+180% упоминаний), но объём — 9 постов за неделю. На таких числах это шум, не тренд." />
      </section>
    </div>
  );
}
