"use client";

import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";

import { DECISION_COLOR, DECISION_LABEL } from "@/lib/format";
import type { DecisionKind } from "@/lib/types";

const OPTIONS: DecisionKind[] = ["ignore", "watch", "research", "prototype"];

/**
 * Единственное место во всём вебе, которое ПИШЕТ в базу.
 *
 * И это главная причина, ради которой веб вообще существует: markdown-отчёт
 * не фиксирует твои решения. Через два месяца таблица decisions — готовая
 * обучающая выборка: видно, какие сигналы ты принимал, а какие игнорировал,
 * и на ней калибруется скоринг.
 */
export function DecisionButtons({
  opportunityId,
  current,
  note,
}: {
  opportunityId: number;
  current: DecisionKind | null;
  note: string | null;
}) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const [value, setValue] = useState<DecisionKind | null>(current);
  const [text, setText] = useState(note ?? "");
  const [error, setError] = useState<string | null>(null);

  async function save(decision: DecisionKind, noteText: string) {
    setError(null);
    const res = await fetch("/api/decision", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ opportunityId, decision, note: noteText }),
    });
    if (!res.ok) {
      setError("не сохранилось — попробуй ещё раз");
      return;
    }
    startTransition(() => router.refresh());
  }

  return (
    <div className="rounded-lg border border-[var(--color-hairline)] bg-[var(--color-surface)] p-4">
      <p className="text-[11px] uppercase tracking-wide text-[var(--color-muted)]">
        Твоё решение
      </p>

      <div className="mt-3 flex flex-wrap gap-2">
        {OPTIONS.map((option) => {
          const active = value === option;
          return (
            <button
              key={option}
              type="button"
              disabled={pending}
              onClick={() => {
                setValue(option);
                void save(option, text);
              }}
              className="rounded px-3 py-1.5 text-xs font-semibold tracking-wide transition disabled:opacity-50"
              style={{
                border: `1px solid ${active ? DECISION_COLOR[option] : "var(--color-axis)"}`,
                background: active ? "rgba(255,255,255,0.06)" : "transparent",
                color: active ? "var(--color-ink)" : "var(--color-ink-2)",
              }}
              aria-pressed={active}
            >
              {DECISION_LABEL[option]}
            </button>
          );
        })}
      </div>

      <textarea
        value={text}
        onChange={(event) => setText(event.target.value)}
        onBlur={() => value && void save(value, text)}
        placeholder="Почему так решил — через месяц это будет важнее самого решения"
        rows={2}
        className="mt-3 w-full resize-y rounded border border-[var(--color-axis)] bg-transparent px-3 py-2 text-sm text-[var(--color-ink)] placeholder:text-[var(--color-muted)] focus:border-[var(--color-s1)] focus:outline-none"
      />

      {error && (
        <p className="mt-2 text-xs" style={{ color: "var(--color-critical)" }}>
          {error}
        </p>
      )}
    </div>
  );
}
