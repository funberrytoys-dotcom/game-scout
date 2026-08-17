/**
 * Микро-график для строки таблицы. Серверный inline SVG, без библиотек.
 *
 * Одна серия — легенда не нужна, заголовок строки её называет.
 * Линия 2px, последняя точка помечена маркером, значения не подписаны
 * (число на каждой точке — анти-паттерн; точное значение стоит рядом
 * в колонке таблицы).
 */

interface Props {
  values: (number | null)[];
  width?: number;
  height?: number;
  color?: string;
  label?: string;
}

export function Sparkline({
  values,
  width = 96,
  height = 24,
  color = "var(--color-s1)",
  label,
}: Props) {
  const points = values.filter((v): v is number => v !== null);
  if (points.length < 2) {
    return (
      <span className="text-[11px] text-[var(--color-muted)]">нет истории</span>
    );
  }

  const min = Math.min(...points);
  const max = Math.max(...points);
  const span = max - min || 1;
  const pad = 3;
  const stepX = (width - pad * 2) / (points.length - 1);

  const coords = points.map((value, i) => {
    const x = pad + i * stepX;
    const y = height - pad - ((value - min) / span) * (height - pad * 2);
    return [x, y] as const;
  });

  const path = coords
    .map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)} ${y.toFixed(1)}`)
    .join(" ");

  const last = coords[coords.length - 1];
  const title =
    label ?? `${points.length} дней, от ${min.toFixed(0)} до ${max.toFixed(0)}`;

  return (
    <svg
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={title}
      className="overflow-visible"
    >
      <title>{title}</title>
      <path
        d={path}
        fill="none"
        stroke={color}
        strokeWidth={2}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      {/* Кольцо цветом поверхности отделяет маркер от линии. */}
      <circle cx={last[0]} cy={last[1]} r={3} fill={color} stroke="var(--color-surface)" strokeWidth={2} />
    </svg>
  );
}
