"""Ежедневный прогон.

Порядок стадий важен: сигналы считаются только после сохранения снимков,
Clone Hunter запускается только по аномалиям, Chief Analyst — последним.

Каждая стадия обязана быть идемпотентной по дате: повторный запуск за тот же
день не должен ломать данные и не должен удваивать записи. Все записи идут
через upsert по (сущность, дата).

Стадии, помеченные TODO, — задание для Claude Code (см. TASKS.md).
Функции и контракт данных уже зафиксированы, дописывать надо тело.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from typing import Any

from ..config import load_config
from ..db import finish_run, insert_run

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Стадии
# ---------------------------------------------------------------------------


def stage_steam(today: date) -> dict[str, Any]:
    """Собрать Steam: обнаружение, детали, сводки по отзывам, снимки.

    Готово к использованию: collectors/steam.py.
    TODO: связать с БД — upsert в games и game_snapshots.
    """
    raise NotImplementedError("см. TASKS.md, шаг 2")


def stage_signals(today: date) -> dict[str, Any]:
    """Пересчитать game_signals за сегодня.

    Математика готова: analysis/signals.py.
    TODO: вытащить ряды снимков, посчитать, разложить перцентили по когорте
    дня, записать в game_signals.
    """
    raise NotImplementedError("см. TASKS.md, шаг 3")


def stage_reddit(today: date) -> dict[str, Any]:
    """Собрать посты и разметить demand-фразы. collectors/reddit.py готов."""
    raise NotImplementedError("см. TASKS.md, шаг 5")


def stage_classify(today: date) -> dict[str, Any]:
    """Классифицировать новые игры и посты в закрытую таксономию."""
    raise NotImplementedError("см. TASKS.md, шаг 4")


def stage_competition(today: date) -> dict[str, Any]:
    """Посчитать насыщение ниш из уже собранных Steam-данных.

    Отдельный источник не нужен — считается по games + game_snapshots.
    analysis/competition.py готов.
    """
    raise NotImplementedError("см. TASKS.md, шаг 6")


def stage_mechanic_scores(today: date) -> dict[str, Any]:
    """Свести всё в mechanic_snapshots: компоненты, TrendScore, статусы."""
    raise NotImplementedError("см. TASKS.md, шаг 7")


def stage_review_mining(today: date) -> dict[str, Any]:
    """Разобрать отзывы у топ-N быстрорастущих игр."""
    raise NotImplementedError("см. TASKS.md, шаг 8")


def stage_clone_hunter(today: date) -> dict[str, Any]:
    """Прогнать Clone Hunter по TOP-N аномалиям."""
    raise NotImplementedError("см. TASKS.md, шаг 8")


def stage_chief_analyst(today: date) -> dict[str, Any]:
    """Отобрать до 5 возможностей и записать в opportunities."""
    raise NotImplementedError("см. TASKS.md, шаг 9")


def stage_predictions(today: date) -> dict[str, Any]:
    """Поставить новые прогнозы и разрешить созревшие.

    Важно: прогноз проверяется ВНЕШНИМ наблюдаемым событием, а не собственным
    будущим баллом. Проверять «score вырос с 77 до 89 → CORRECT» бессмысленно:
    это автокорреляция, система оценивает себя своей же оценкой.
    """
    raise NotImplementedError("см. TASKS.md, шаг 10")


STAGES = [
    ("steam", stage_steam),
    ("signals", stage_signals),
    ("reddit", stage_reddit),
    ("classify", stage_classify),
    ("competition", stage_competition),
    ("mechanic_scores", stage_mechanic_scores),
    ("review_mining", stage_review_mining),
    ("clone_hunter", stage_clone_hunter),
    ("chief_analyst", stage_chief_analyst),
    ("predictions", stage_predictions),
]


# ---------------------------------------------------------------------------
# Оркестрация
# ---------------------------------------------------------------------------


def run(today: date | None = None, only: list[str] | None = None) -> int:
    today = today or date.today()
    cfg = load_config()
    enabled = cfg.stages
    run_id = insert_run()
    stats: dict[str, Any] = {}
    failed: list[str] = []

    try:
        for name, fn in STAGES:
            if only and name not in only:
                continue
            # Явно выключённые контуры пропускаем без ошибки.
            if name in enabled and not enabled[name]:
                log.info("стадия %s выключена в settings.yaml", name)
                stats[name] = {"skipped": True}
                continue

            log.info("→ стадия %s", name)
            try:
                stats[name] = fn(today)
            except NotImplementedError as exc:
                log.warning("стадия %s не реализована: %s", name, exc)
                stats[name] = {"not_implemented": True}
            except Exception as exc:
                # Одна упавшая стадия не должна валить весь ночной прогон:
                # частичные данные лучше, чем отсутствие данных.
                log.exception("стадия %s упала", name)
                stats[name] = {"error": str(exc)}
                failed.append(name)

        status = "failed" if failed else "ok"
        finish_run(
            run_id,
            status=status,
            stats=stats,
            error=("упали стадии: " + ", ".join(failed)) if failed else None,
        )
        return 1 if failed else 0

    except Exception as exc:
        finish_run(run_id, status="failed", stats=stats, error=str(exc))
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="Game Scout — ежедневный прогон")
    parser.add_argument("--date", help="YYYY-MM-DD, по умолчанию сегодня")
    parser.add_argument("--only", nargs="*", help="запустить только указанные стадии")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    target = date.fromisoformat(args.date) if args.date else None
    return run(target, args.only)


if __name__ == "__main__":
    sys.exit(main())
