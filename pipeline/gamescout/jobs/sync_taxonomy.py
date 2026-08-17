"""Синхронизация taxonomy.yaml -> таблица taxonomy.

Единственный источник правды — YAML. Запускать после каждой правки файла:

    python -m gamescout.jobs.sync_taxonomy

Записи никогда не удаляются, только деактивируются (active=false) — вся
история в mechanic_snapshots завязана на taxonomy_id, и удаление порвёт её.
"""

from __future__ import annotations

import logging
import sys

from ..config import load_config
from ..db import client, select_all, upsert

log = logging.getLogger(__name__)

SECTIONS = {
    "mechanics": "mechanic",
    "themes": "theme",
    "visual_styles": "setting",
    "session_shapes": "session_shape",
}


def build_rows() -> list[dict]:
    tax = load_config().taxonomy
    rows: list[dict] = []
    seen: set[str] = set()

    for section, kind in SECTIONS.items():
        for item in tax.get(section, []):
            slug = item["slug"]
            if slug in seen:
                raise ValueError(f"дубль slug в taxonomy.yaml: {slug}")
            seen.add(slug)
            rows.append(
                {
                    "slug": slug,
                    "kind": kind,
                    "label": item["label"],
                    "aliases": item.get("aliases", []),
                    "description": item.get("description"),
                    "build_prior": item.get("build_prior"),
                    "active": True,
                }
            )
    return rows


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    rows = build_rows()
    upsert("taxonomy", rows, on_conflict="slug")

    # Всё, чего больше нет в YAML, деактивируем.
    yaml_slugs = {r["slug"] for r in rows}
    existing = select_all("taxonomy", "id,slug,active")
    stale = [r["slug"] for r in existing if r["slug"] not in yaml_slugs and r["active"]]
    if stale:
        client().table("taxonomy").update({"active": False}).in_("slug", stale).execute()
        log.warning("деактивировано записей: %s (%s)", len(stale), ", ".join(stale[:10]))

    log.info("таксономия синхронизирована: %s активных записей", len(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
