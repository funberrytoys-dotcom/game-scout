import { fmtNum, fmtPrice } from "@/lib/format";
import type { GameRow } from "@/lib/types";

/**
 * Карточка игры для дашборда.
 *
 * Порядок чтения задан намеренно: сначала балл (стоит ли вообще смотреть),
 * потом три компоненты (почему такой балл), потом факты (можно проверить),
 * и только затем теги и ссылка. Цвет нигде не работает без числа рядом —
 * это правило палитры проекта, а не украшение.
 */

/** Ступень лестницы под балл. Ярче = выше, как и у статусов механик. */
function band(score: number | null | undefined): { color: string; label: string } {
  if (score == null) return { color: "var(--color-muted)", label: "нет данных" };
  if (score >= 75) return { color: "var(--color-rank-4)", label: "делать" };
  if (score >= 60) return { color: "var(--color-rank-3)", label: "смотреть" };
  if (score >= 45) return { color: "var(--color-rank-2)", label: "мимо" };
  return { color: "var(--color-rank-1)", label: "не наше" };
}

function Bar({ value, color }: { value: number | null | undefined; color: string }) {
  return (
    <div className="h-1 w-full overflow-hidden rounded-full bg-[var(--color-grid)]">
      <div
        className="h-full rounded-full"
        style={{ width: `${Math.max(0, Math.min(100, value ?? 0))}%`, background: color }}
      />
    </div>
  );
}

/** Компонента оценки: подпись, число, полоса. Число обязательно — цвет один не считается. */
function Component({
  label,
  value,
  hint,
}: {
  label: string;
  value: number | null | undefined;
  hint: string;
}) {
  return (
    <div title={hint}>
      <div className="mb-1 flex items-baseline justify-between gap-2">
        <span className="text-[11px] uppercase tracking-wide text-[var(--color-muted)]">
          {label}
        </span>
        <span className="tabular text-xs text-[var(--color-ink-2)]">
          {value == null ? "—" : Math.round(value)}
        </span>
      </div>
      <Bar value={value} color="var(--color-s1)" />
    </div>
  );
}

/** Факт: число крупно, подпись мелко. Плотнее таблицы и читается по диагонали. */
function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="tabular text-sm text-[var(--color-ink)]">{value}</div>
      <div className="text-[10px] uppercase tracking-wide text-[var(--color-muted)]">
        {label}
      </div>
    </div>
  );
}

export function GameCard({ row }: { row: GameRow }) {
  const solo = row.solo_score ?? null;
  const { color, label } = band(solo);
  const accel = row.acceleration ?? null;

  return (
    <article className="flex flex-col overflow-hidden rounded-xl border border-[var(--color-hairline)] bg-[var(--color-surface)]">
      {row.header_image && (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          src={row.header_image}
          alt=""
          className="h-28 w-full object-cover opacity-90"
          loading="lazy"
        />
      )}

      <div className="flex flex-1 flex-col gap-3 p-4">
        <header className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h3 className="truncate text-sm font-semibold">{row.name}</h3>
            <p className="truncate text-xs text-[var(--color-muted)]">
              {row.developer ?? "разработчик неизвестен"}
            </p>
          </div>
          <div className="shrink-0 text-right">
            <div className="tabular text-2xl leading-none" style={{ color }}>
              {solo == null ? "—" : Math.round(solo)}
            </div>
            <div className="text-[10px] uppercase tracking-wide" style={{ color }}>
              {label}
            </div>
          </div>
        </header>

        <div className="grid grid-cols-3 gap-2">
          <Component
            label="просто"
            value={row.build_score}
            hint="Сложность паттерна по build_prior механик. Берётся минимум: сложность игры определяет самая тяжёлая её часть."
          />
          <Component
            label="соло"
            value={row.solo_fit_score}
            hint="Подъёмность одному человеку по тегам Steam. MMO и открытый мир обнуляют, кооп тянет вниз, 2D и синглплеер вверх."
          />
          <Component
            label="тренд"
            value={row.trend_score}
            hint="Перцентиль скорости внутри когорты дня, приподнятый ускорением."
          />
        </div>

        <div className="grid grid-cols-4 gap-2 border-t border-[var(--color-grid)] pt-3">
          <Fact label="отзывов" value={fmtNum(row.reviews_total)} />
          <Fact label="в день" value={fmtNum(row.velocity_7d)} />
          <Fact
            label="ускор."
            value={accel == null ? "—" : `${accel > 0 ? "+" : ""}${Math.round(accel * 100)}%`}
          />
          <Fact
            label="позитив"
            value={row.positive_percent == null ? "—" : `${Math.round(row.positive_percent)}%`}
          />
        </div>

        {row.steam_tags?.length > 0 && (
          <ul className="flex flex-wrap gap-1">
            {row.steam_tags.slice(0, 5).map((tag) => (
              <li
                key={tag}
                className="rounded border border-[var(--color-grid)] px-1.5 py-0.5 text-[10px] text-[var(--color-ink-2)]"
              >
                {tag}
              </li>
            ))}
          </ul>
        )}

        <footer className="mt-auto flex items-center justify-between gap-2 pt-1">
          <span className="flex items-center gap-2 text-xs text-[var(--color-muted)]">
            <span className="tabular">{fmtPrice(row.price_cents)}</span>
            <span>·</span>
            <span className="tabular">{fmtNum(row.days_since_release)} дн.</span>
            {row.ai_disclosure && (
              <span
                title={row.ai_disclosure}
                className="rounded border border-[var(--color-warning)] px-1 text-[10px] text-[var(--color-warning)]"
              >
                ИИ
              </span>
            )}
          </span>
          <a
            href={row.url ?? `https://store.steampowered.com/app/${row.steam_appid}/`}
            target="_blank"
            rel="noreferrer"
            className="text-xs text-[var(--color-ink-2)] underline-offset-2 hover:text-[var(--color-ink)] hover:underline"
          >
            Steam ↗
          </a>
        </footer>

        {row.is_anomaly && row.anomaly_reason && (
          <p className="text-[11px] leading-snug text-[var(--color-serious)]">
            ⚑ {row.anomaly_reason}
          </p>
        )}

        {row.short_desc && (
          <p className="line-clamp-2 text-[11px] leading-snug text-[var(--color-muted)]">
            {row.short_desc}
          </p>
        )}
      </div>
    </article>
  );
}
