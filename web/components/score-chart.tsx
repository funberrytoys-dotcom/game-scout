/**
 * История балла механики. Серверный inline SVG, без библиотек.
 *
 * Правила из dataviz-гайдлайна, которые здесь соблюдены:
 *   * одна ось Y — никаких вторых шкал;
 *   * сетка и оси рецессивные, текст в muted-чернилах, а не цветом серии;
 *   * подписаны только крайние точки, а не каждая;
 *   * у каждой точки <title> — нативный тултип без единой строчки JS;
 *   * под графиком таблица тех же данных (текстовая альтернатива).
 */

import { fmtDate } from "@/lib/format";

interface Point {
  date: string;
  value: number | null;
}

interface Props {
  points: Point[];
  width?: number;
  height?: number;
  color?: string;
  seriesName?: string;
  yMax?: number;
}

export function ScoreChart({
  points,
  width = 720,
  height = 220,
  color = "var(--color-s1)",
  seriesName = "Trend Score",
  yMax = 100,
}: Props) {
  const known = points.filter((p) => p.value !== null);
  if (known.length < 2) {
    return (
      <p className="text-sm text-[var(--color-muted)]">
        Истории пока меньше двух дней — график появится, когда накопятся данные.
      </p>
    );
  }

  const padL = 34;
  const padR = 16;
  const padT = 12;
  const padB = 26;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const stepX = plotW / (known.length - 1);
  const x = (i: number) => padL + i * stepX;
  const y = (v: number) => padT + plotH - (v / yMax) * plotH;

  const coords = known.map((p, i) => [x(i), y(p.value as number)] as const);
  const path = coords
    .map(([px, py], i) => `${i === 0 ? "M" : "L"}${px.toFixed(1)} ${py.toFixed(1)}`)
    .join(" ");

  const ticks = [0, 25, 50, 75, 100].filter((t) => t <= yMax);
  const labelEvery = Math.max(1, Math.ceil(known.length / 6));

  return (
    <figure className="m-0">
      <svg
        width="100%"
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={`${seriesName} за ${known.length} дней`}
        className="block"
      >
        <title>{`${seriesName} за ${known.length} дней`}</title>

        {ticks.map((t) => (
          <g key={t}>
            <line
              x1={padL}
              x2={width - padR}
              y1={y(t)}
              y2={y(t)}
              stroke="var(--color-grid)"
              strokeWidth={1}
            />
            <text
              x={padL - 8}
              y={y(t) + 4}
              textAnchor="end"
              fontSize={11}
              fill="var(--color-muted)"
              className="tabular"
            >
              {t}
            </text>
          </g>
        ))}

        <line
          x1={padL}
          x2={width - padR}
          y1={y(0)}
          y2={y(0)}
          stroke="var(--color-axis)"
          strokeWidth={1}
        />

        <path
          d={path}
          fill="none"
          stroke={color}
          strokeWidth={2}
          strokeLinecap="round"
          strokeLinejoin="round"
        />

        {coords.map(([px, py], i) => (
          <g key={known[i].date}>
            {/* Цель наведения крупнее самой точки. */}
            <circle cx={px} cy={py} r={10} fill="transparent">
              <title>{`${fmtDate(known[i].date)}: ${known[i].value}`}</title>
            </circle>
            {(i === 0 || i === coords.length - 1) && (
              <circle
                cx={px}
                cy={py}
                r={4}
                fill={color}
                stroke="var(--color-surface)"
                strokeWidth={2}
              />
            )}
          </g>
        ))}

        {/* Прямая подпись последнего значения вместо легенды: серия одна. */}
        <text
          x={coords[coords.length - 1][0] - 6}
          y={coords[coords.length - 1][1] - 12}
          textAnchor="end"
          fontSize={12}
          fill="var(--color-ink)"
          className="tabular"
        >
          {known[known.length - 1].value}
        </text>

        {known.map((p, i) =>
          i % labelEvery === 0 || i === known.length - 1 ? (
            <text
              key={p.date}
              x={x(i)}
              y={height - 8}
              textAnchor="middle"
              fontSize={11}
              fill="var(--color-muted)"
            >
              {p.date.slice(5)}
            </text>
          ) : null,
        )}
      </svg>

      <details className="mt-3">
        <summary className="cursor-pointer text-xs text-[var(--color-muted)] hover:text-[var(--color-ink-2)]">
          Показать таблицей
        </summary>
        <table className="mt-2 w-full text-xs tabular">
          <thead>
            <tr className="text-left text-[var(--color-muted)]">
              <th className="py-1 font-normal">Дата</th>
              <th className="py-1 font-normal">{seriesName}</th>
            </tr>
          </thead>
          <tbody>
            {known
              .slice()
              .reverse()
              .map((p) => (
                <tr key={p.date} className="border-t border-[var(--color-grid)]">
                  <td className="py-1 text-[var(--color-ink-2)]">{p.date}</td>
                  <td className="py-1">{p.value}</td>
                </tr>
              ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}
