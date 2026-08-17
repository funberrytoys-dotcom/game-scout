"""Доступ к Supabase.

Пайплайн ходит под service_role — RLS обходится. Ключ никогда не должен
попадать в веб-приложение и в клиентский бандл.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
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
    order: str | None = None,
    desc: bool = False,
) -> list[dict[str, Any]]:
    """SELECT с автоматической пагинацией через 1000-строчный лимит."""
    db = client()
    out: list[dict[str, Any]] = []
    offset = 0
    while True:
        q = db.table(table).select(columns)
        for key, value in (filters or {}).items():
            if isinstance(value, (list, tuple)):
                q = q.in_(key, list(value))
            else:
                q = q.eq(key, value)
        if order:
            q = q.order(order, desc=desc)
        res = q.range(offset, offset + PAGE_SIZE - 1).execute()
        batch = res.data or []
        out.extend(batch)
        if len(batch) < PAGE_SIZE:
            return out
        offset += PAGE_SIZE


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
            "finished_at": "now()",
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
