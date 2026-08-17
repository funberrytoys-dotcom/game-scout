export function EmptyState({
  title,
  hint,
}: {
  title: string;
  hint?: string;
}) {
  return (
    <div className="rounded-lg border border-dashed border-[var(--color-axis)] px-5 py-10 text-center">
      <p className="text-sm text-[var(--color-ink-2)]">{title}</p>
      {hint && (
        <p className="mt-2 text-xs text-[var(--color-muted)]">{hint}</p>
      )}
    </div>
  );
}

/**
 * Пустой радар — это нормальный ответ, а не поломка.
 * Chief Analyst обязан уметь сказать «сегодня ничего», иначе он начнёт
 * добирать возможности до пяти штук просто чтобы заполнить отчёт.
 */
export function QuietDay({ note }: { note?: string | null }) {
  return (
    <div className="rounded-lg border border-[var(--color-hairline)] bg-[var(--color-surface)] px-5 py-8">
      <p className="text-sm">Сегодня ничего не прошло порог.</p>
      <p className="mt-2 text-xs text-[var(--color-muted)]">
        Это рабочий результат, а не сбой. Тихий день лучше, чем пять
        придуманных возможностей.
      </p>
      {note && (
        <p className="mt-4 border-t border-[var(--color-grid)] pt-3 text-xs text-[var(--color-ink-2)]">
          {note}
        </p>
      )}
    </div>
  );
}
