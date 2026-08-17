import type { DecisionKind, MechanicStatus } from "./types";

export const STATUS_LABEL: Record<MechanicStatus, string> = {
  new: "NEW",
  watch: "WATCH",
  rising: "RISING",
  strong: "STRONG",
  hot: "HOT",
  declining: "DECLINING",
  dead: "DEAD",
};

/**
 * Порядковая лестница на тёмной поверхности: ярче = выше.
 * DECLINING берёт статусный «serious», а не ступень лестницы — это состояние,
 * а не уровень. Цвет нигде не работает без подписи рядом.
 */
export const STATUS_COLOR: Record<MechanicStatus, string> = {
  new: "var(--color-muted)",
  dead: "var(--color-muted)",
  watch: "var(--color-rank-1)",
  rising: "var(--color-rank-2)",
  strong: "var(--color-rank-3)",
  hot: "var(--color-rank-4)",
  declining: "var(--color-serious)",
};

export const DECISION_LABEL: Record<DecisionKind, string> = {
  ignore: "IGNORE",
  watch: "WATCH",
  research: "RESEARCH",
  prototype: "PROTOTYPE",
};

export const DECISION_COLOR: Record<DecisionKind, string> = {
  ignore: "var(--color-muted)",
  watch: "var(--color-rank-2)",
  research: "var(--color-warning)",
  prototype: "var(--color-good)",
};

export function fmtNum(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined) return "—";
  return value.toLocaleString("ru-RU", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function fmtDelta(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(1)}`;
}

export function fmtPercent(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return `${Math.round(value * 100)}%`;
}

export function fmtPrice(cents: number | null | undefined): string {
  if (cents === null || cents === undefined) return "—";
  if (cents === 0) return "Free";
  return `$${(cents / 100).toFixed(2)}`;
}

export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString("ru-RU", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

export function prototypeRange(
  min: number | null | undefined,
  max: number | null | undefined,
): string {
  if (!min && !max) return "—";
  if (min && max && min !== max) return `${min}–${max} дней`;
  return `${min ?? max} дней`;
}
