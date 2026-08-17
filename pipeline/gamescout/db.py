"""Доступ к Supabase.

Пайплайн ходит под service_role — RLS обходится. Ключ никогда не должен
попадать в веб-приложение и в клиентский бандл.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from supabase import Client, create_client

from .config import env

log = logging.getLogger(__name__)

# Supabase отдаёт максимум 1000 строк за запрос — пагинируем явно.
PAGE_SIZE = 1000
# Батч на upsert. Больше — риск таймаута на бесплатном тарифе.
UPSERT_BATCH = 500


@lru_cache(maxsize=1)
def client() -> Client:
    return create_client(
        env("SUPABASE_URL"),
        env("SUPABASE_SERVICE_ROLE_KEY"),
    )


def upsert(table: str, rows: Sequence[dict[str, Any]], on_conflict: str) -> int:
    """Батчевый upsert. Возвращает количество отправленных строк."""
    if not rows:
        return 0
    sent = 0
    db = client()
    for start in range(0, len(rows), UPSERT_BATCH):
        chunk = list(rows[start : start + UPSERT_BATCH])
        db.table(table).upsert(chunk, on_conflict=on_conflict).execute()
        sent += len(chunk)
    log.info("upsert %s: %s строк", table, sent)
    return sent


def select_all(
    table: str,
    columns: str = "*",
    *,
    filters: dict[str, Any] | None = None,
    gte: dict[str, Any] | None = None,
    lte: dict[str, Any] | None = None,
    is_: dict[str, Any] | None = None,
    order: str | None = None,
    desc: bool = False,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """SELECT с автоматической пагинацией через 1000-строчный лимит.

    `filters` — равенство (или IN для списка), `gte`/`lte` — диапазоны
    (нужны почти всем стадиям: «снимки за последние 60 дней»), `is_` — для
    сравнения с null. Пагинация обязательна: без неё Supabase молча
    возвращает первую тысячу строк, и пайплайн считает по огрызку данных.
    """
    db = client()
    out: list[dict[str, Any]] = []
    offset = 0
    while True:
        q = db.table(table).select(columns)
        for key, value in (filters or {}).items():
            if isinstance(value, (list, tuple, set)):
                q = q.in_(key, list(value))
            else:
                q = q.eq(key, value)
        for key, value in (gte or {}).items():
            q = q.gte(key, value)
        for key, value in (lte or {}).items():
            q = q.lte(key, value)
        for key, value in (is_ or {}).items():
            q = q.is_(key, value)
        if order:
            q = q.order(order, desc=desc)

        page = PAGE_SIZE if limit is None else min(PAGE_SIZE, limit - len(out))
        if page <= 0:
            return out
        res = q.range(offset, offset + page - 1).execute()
        batch = res.data or []
        out.extend(batch)
        if len(batch) < page:
            return out
        if limit is not None and len(out) >= limit:
            return out
        offset += page


def upsert_returning(
    table: str, rows: Sequence[dict[str, Any]], on_conflict: str
) -> list[dict[str, Any]]:
    """Upsert, который отдаёт записанные строки — нужен там, где дальше
    требуется id (opportunities, clone_reports, review_insights)."""
    if not rows:
        return []
    out: list[dict[str, Any]] = []
    db = client()
    for start in range(0, len(rows), UPSERT_BATCH):
        chunk = list(rows[start : start + UPSERT_BATCH])
        res = db.table(table).upsert(chunk, on_conflict=on_conflict).execute()
        out.extend(res.data or [])
    log.info("upsert %s: %s строк", table, len(out))
    return out


def insert_rows(table: str, rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    if not rows:
        return []
    out: list[dict[str, Any]] = []
    db = client()
    for start in range(0, len(rows), UPSERT_BATCH):
        chunk = list(rows[start : start + UPSERT_BATCH])
        res = db.table(table).insert(chunk).execute()
        out.extend(res.data or [])
    log.info("insert %s: %s строк", table, len(out))
    return out


def delete_ids(table: str, column: str, ids: Sequence[Any]) -> int:
    if not ids:
        return 0
    client().table(table).delete().in_(column, list(ids)).execute()
    log.info("delete %s: %s строк", table, len(ids))
    return len(ids)


def insert_run() -> int:
    res = client().table("pipeline_runs").insert({"status": "running"}).execute()
    return res.data[0]["id"]


def finish_run(
    run_id: int,
    *,
    status: str,
    stats: dict[str, Any] | None = None,
    error: str | None = None,
    tokens: int | None = None,
    cost: float | None = None,
) -> None:
    client().table("pipeline_runs").update(
        {
            "status": status,
            # Не 'now()': PostgREST передаёт значение строкой, а Postgres
            # такой литерал не принимает (специальное значение — 'now',
            # без скобок). Отправляем настоящий timestamp.
            "finished_at": datetime.now(UTC).isoformat(),
            "stage_stats": stats or {},
            "error": error,
            "llm_tokens": tokens,
            "llm_cost_usd": cost,
        }
    ).eq("id", run_id).execute()


def taxonomy_index() -> dict[str, int]:
    """slug -> id. Нужен всем классификаторам."""
    rows = select_all("taxonomy", "id,slug")
    return {r["slug"]: r["id"] for r in rows}


def chunked(items: Iterable[Any], size: int) -> Iterable[list[Any]]:
    batch: list[Any] = []
    for item in items:
        batch.append(item)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch
