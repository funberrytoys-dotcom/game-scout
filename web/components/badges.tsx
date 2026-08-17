import {
  DECISION_COLOR,
  DECISION_LABEL,
  STATUS_COLOR,
  STATUS_LABEL,
} from "@/lib/format";
import type { DecisionKind, MechanicStatus } from "@/lib/types";

/** Цвет здесь никогда не единственный носитель смысла — подпись всегда рядом. */

export function StatusBadge({ status }: { status: MechanicStatus | null }) {
  if (!status) return <span className="text-[var(--color-muted)]">—</span>;
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded px-1.5 py-0.5 text-[11px] font-medium tracking-wide"
      style={{ background: "rgba(255,255,255,0.04)", color: "var(--color-ink-2)" }}
    >
      <span
        aria-hidden
        className="inline-block size-2 rounded-full"
        style={{ background: STATUS_COLOR[status] }}
      />
      {STATUS_LABEL[status]}
    </span>
  );
}

export function DecisionBadge({
  decision,
  muted = false,
}: {
  decision: DecisionKind;
  muted?: boolean;
}) {
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded px-2 py-0.5 text-[11px] font-semibold tracking-wide"
      style={{
        background: muted ? "transparent" : "rgba(255,255,255,0.05)",
        color: muted ? "var(--color-muted)" : "var(--color-ink)",
        border: `1px solid ${DECISION_COLOR[decision]}`,
      }}
    >
      <span
        aria-hidden
        className="inline-block size-2 rounded-full"
        style={{ background: DECISION_COLOR[decision] }}
      />
      {DECISION_LABEL[decision]}
    </span>
  );
}

export function ScoreTile({
  label,
  value,
  suffix = "",
}: {
  label: string;
  value: number | string | null;
  suffix?: string;
}) {
  return (
    <div className="rounded-lg border border-[var(--color-hairline)] bg-[var(--color-surface)] px-3 py-2">
      <div className="text-[11px] uppercase tracking-wide text-[var(--color-muted)]">
        {label}
      </div>
      <div className="mt-0.5 text-xl tabular">
        {value === null || value === undefined ? (
          <span className="text-[var(--color-muted)]">—</span>
        ) : (
          <>
            {value}
            <span className="text-sm text-[var(--color-ink-2)]">{suffix}</span>
          </>
        )}
      </div>
    </div>
  );
}

/** Значимость важнее красивого процента — предупреждение видно всегда. */
export function InsignificantWarning() {
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded px-1.5 py-0.5 text-[11px]"
      style={{ color: "var(--color-warning)" }}
      title="Объёма данных не хватает: процент роста на таких числах статистически неотличим от шума"
    >
      <span aria-hidden>⚠</span> мало данных
    </span>
  );
}
