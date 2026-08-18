"""Восстановление истории Steam задним числом.

Делается ОДИН раз, до первого ежедневного прогона. Без этого система две
недели молчит (все сигналы — дельты), а девяностодневные сравнения появляются
через три месяца, то есть план ломается о собственную тридцатидневную метрику.

Механика восстановления — в collectors/steam_backfill.py: у каждого отзыва
есть timestamp_created, выгрузка с filter=recent идёт по убыванию даты, значит
кривая «отзывов в день» строится ретроспективно, а накопительный итог на любую
прошлую дату получается вычитанием из сегодняшнего.

Здесь только оркестрация: кого восстанавливать, в каком порядке, куда писать
и что нельзя перетирать.

    python -m gamescout.jobs.backfill --limit 20 --dry-run   # проверка
    python -m gamescout.jobs.backfill                        # полный прогон

Повторный запуск продолжает с того места, где остановились: игры, у которых
история уже есть, пропускаются.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from ..analysis import aggregate as agg
from ..collectors.steam import SteamClient, SteamGame
from ..collectors.steam_backfill import is_backfillable, reconstruct_history
from ..config import load_config
from ..db import select_all, upsert

log = logging.getLogger(__name__)

# Игра считается восстановленной, если у неё уже есть столько дней истории.
ENOUGH_HISTORY_DAYS = 30


def _game_row(game: SteamGame) -> dict[str, Any]:
    """Строка games без steam_tags — и это осознанно.

    app_details отдаёт только жанры («Indie», «Casual»), а страница с
    пользовательскими тегами — это ещё один запрос на каждую игру. Пустое
    поле тегов служит ежедневной стадии сигналом «детали не собраны»,
    и она доберёт настоящие теги сама. Записать сюда жанры значило бы
    выключить этот механизм и оставить классификатор без данных.
    """
    return {
        "steam_appid": game.appid,
        "name": game.name,
        "url": game.url,
        "release_date": game.release_date.isoformat() if game.release_date else None,
        "is_released": game.is_released,
        "price_cents": game.price_cents,
        "developer": game.developer,
        "publisher": game.publisher,
        "short_desc": game.short_desc,
        "header_image": game.header_image,
    }


def _restored_depth(today: date) -> dict[int, tuple[date, int]]:
    """game_id -> (самая ранняя восстановленная дата, число дней).

    Нужно для возобновления. Считать «готово» по числу дней нельзя: игра,
    вышедшая неделю назад, тридцати дней истории не наберёт никогда и на
    каждом перезапуске качалась бы заново.
    """
    out: dict[int, tuple[date, int]] = {}
    for row in select_all(
        "game_snapshots",
        "game_id,date,source",
        gte={"date": (today - timedelta(days=400)).isoformat()},
    ):
        if row.get("source") != "backfill":
            continue
        day = agg.as_date(row.get("date"))
        if day is None:
            continue
        game_id = int(row["game_id"])
        first, count = out.get(game_id, (day, 0))
        out[game_id] = (min(first, day), count + 1)
    return out


def _is_done(
    depth: tuple[date, int] | None, released: date | None, cutoff: date
) -> bool:
    """Глубже уже не копнуть: дошли до релиза, до края окна или до 30 дней."""
    if depth is None:
        return False
    first, count = depth
    if count >= ENOUGH_HISTORY_DAYS:
        return True
    if released is not None and first <= released:
        return True
    return first <= cutoff


def run(
    *,
    days: int | None = None,
    limit: int | None = None,
    appids: list[int] | None = None,
    pool: int | None = None,
    pool_file: str | None = None,
    dry_run: bool = False,
    force: bool = False,
    today: date | None = None,
) -> int:
    today = today or date.today()
    cfg = load_config().steam
    bf = cfg.get("backfill", {})
    if not bf.get("enabled", True) and not appids:
        log.warning("backfill выключен в steam.yaml")
        return 0

    days = days or int(bf.get("days", 120))
    max_reviews = int(bf.get("max_reviews_per_game", 20000))
    max_games = limit or int(bf.get("max_games_per_run", 250))
    min_reviews = int(cfg.get("discovery", {}).get("min_reviews_to_track", 10))

    steam = SteamClient()

    if appids:
        candidates = list(appids)
    else:
        # Поиск отдаёт релизы по убыванию даты, примерно 80 игр в день.
        # Если просто взять первые 250, восстановится история за три
        # последних дня — то есть ровно то, чего у системы и так навалом.
        # Поэтому берём глубокий пул и идём по нему с шагом: покрытие
        # получается равномерным по всему окну.
        pool_size = pool or int(bf.get("discovery_pool", 10000))
        # Сбор пула — 200 запросов к поиску подряд, самая рискованная часть
        # по лимитам. Делаем его один раз и кладём на диск: перезапуск после
        # обрыва не должен стоить ещё двухсот запросов.
        cache = Path(pool_file) if pool_file else None
        if cache is not None and cache.exists():
            pool = [int(x) for x in cache.read_text().split() if x.strip().isdigit()]
            log.info("пул взят из %s", cache)
        else:
            pool = steam.discover(unreleased=False, max_games=pool_size)
            if cache is not None:
                cache.write_text(chr(10).join(str(a) for a in pool), encoding="utf-8")
                log.info("пул сохранён в %s", cache)
        step = max(1, len(pool) // max(max_games * 2, 1))
        candidates = pool[::step]
        log.info(
            "пул %s релизов, шаг %s, к проверке %s игр", len(pool), step, len(candidates)
        )

    cutoff = today - timedelta(days=days)

    known_ids: dict[int, int] = {}
    released_at: dict[int, date | None] = {}
    depth: dict[int, tuple[date, int]] = {}
    if not dry_run:
        rows = select_all("games", "id,steam_appid,release_date")
        known_ids = {int(r["steam_appid"]): int(r["id"]) for r in rows}
        released_at = {
            int(r["id"]): agg.as_date(r.get("release_date")) for r in rows
        }
        depth = _restored_depth(today)
    stats = {
        "candidates": len(candidates),
        "restored": 0,
        "snapshots": 0,
        "skipped_old": 0,
        "skipped_unreleased": 0,
        "skipped_review_count": 0,
        "skipped_done": 0,
        "skipped_not_a_game": 0,
        "errors": 0,
    }
    started = time.monotonic()

    for index, appid in enumerate(candidates, 1):
        if stats["restored"] >= max_games:
            break

        game_id = known_ids.get(appid)
        if not force and game_id is not None and _is_done(
            depth.get(game_id), released_at.get(game_id), cutoff
        ):
            stats["skipped_done"] += 1
            continue

        try:
            game = steam.app_details(appid)
            if game is None:
                stats["skipped_not_a_game"] += 1
                continue
            if not game.is_released:
                stats["skipped_unreleased"] += 1
                continue
            if game.release_date is not None and game.release_date < cutoff:
                # Список отсортирован по дате релиза — дальше только старее.
                stats["skipped_old"] += 1
                if not appids:
                    log.info("дошли до релизов старше %s дней, останавливаемся", days)
                    break
                continue

            summary = steam.review_summary(appid)
            total = summary.total if summary else None
            # Ни игры без отзывов, ни гиганты на сотни тысяч: у первых нечего
            # восстанавливать, вторые упрутся в лимиты на часы и системе всё
            # равно неинтересны — цель в маленьких быстрорастущих.
            if not is_backfillable(total, max_reviews) or (total or 0) < min_reviews:
                stats["skipped_review_count"] += 1
                continue

            game_started = time.monotonic()
            rows = reconstruct_history(
                steam, appid, days=days, max_reviews=max_reviews, today=today
            )
        except Exception:
            log.exception("appid=%s: восстановление упало", appid)
            stats["errors"] += 1
            continue

        if not rows:
            continue

        # Восстановление идёт назад от сегодняшнего итога и доходит до края
        # окна независимо от даты релиза: у игры, вышедшей вчера, получается
        # 120 дней «истории» с постоянным остатком непросмотренных отзывов.
        # Дельты там нулевые, то есть скорость это не искажает, но снимок
        # игры за дату до её выхода — выдуманные данные, и в базе им не место.
        if game.release_date is not None:
            released = game.release_date.isoformat()
            rows = [r for r in rows if r["date"] >= released]
            if not rows:
                continue

        log.info(
            "[%s/%s] appid=%s «%s»: отзывов %s, восстановлено дней %s, %.0f c",
            index,
            len(candidates),
            appid,
            game.name,
            total,
            len(rows),
            time.monotonic() - game_started,
        )

        if dry_run:
            log.info(
                "    %s … %s, приросты за последнюю неделю: %s",
                rows[-1]["date"],
                rows[0]["date"],
                [r["reviews_delta_24h"] for r in rows[:7]],
            )
            stats["restored"] += 1
            stats["snapshots"] += len(rows)
            continue

        upsert("games", [_game_row(game)], on_conflict="steam_appid")
        if game_id is None:
            found = select_all("games", "id,steam_appid", filters={"steam_appid": appid})
            if not found:
                log.error("appid=%s: строка games не нашлась после upsert", appid)
                stats["errors"] += 1
                continue
            game_id = int(found[0]["id"])
            known_ids[appid] = game_id

        # Живой замер за дату всегда выигрывает: бэкфилл — это оценка,
        # полученная вычитанием, и перетирать ею факт нельзя.
        live_dates = [
            r["date"]
            for r in select_all(
                "game_snapshots",
                "date,source",
                filters={"game_id": game_id, "source": "live"},
            )
        ]
        payload = agg.drop_live_dates(rows, live_dates)
        for row in payload:
            row["game_id"] = game_id

        upsert("game_snapshots", payload, on_conflict="game_id,date")
        stats["restored"] += 1
        stats["snapshots"] += len(payload)

    stats["seconds"] = round(time.monotonic() - started)
    log.info("бэкфилл закончен: %s", stats)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Game Scout — восстановление истории Steam"
    )
    parser.add_argument("--days", type=int, help="глубина восстановления")
    parser.add_argument("--limit", type=int, help="сколько игр восстановить")
    parser.add_argument("--appids", help="конкретные appid через запятую")
    parser.add_argument(
        "--pool-file",
        help="файл со списком appid; если есть — берётся оттуда, иначе туда пишется",
    )
    parser.add_argument(
        "--pool",
        type=int,
        help="глубина списка релизов; меньше — быстрее проба, уже покрытие",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="ничего не писать в БД, только показать, что получилось бы",
    )
    parser.add_argument(
        "--force", action="store_true", help="восстанавливать заново даже если история есть"
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    appids = (
        [int(a) for a in args.appids.split(",") if a.strip()] if args.appids else None
    )
    return run(
        days=args.days,
        limit=args.limit,
        appids=appids,
        pool=args.pool,
        pool_file=args.pool_file,
        dry_run=args.dry_run,
        force=args.force,
    )


if __name__ == "__main__":
    sys.exit(main())
