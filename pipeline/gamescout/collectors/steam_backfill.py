"""Восстановление истории Steam задним числом.

Зачем это нужно.

Вся система построена на дельтах, значит в обычном сценарии первые две
недели она не выдаёт ничего, а 90-дневные сравнения появляются через три
месяца. При этом главная метрика MVP стоит на 30 днях — то есть план
ломается о собственную метрику.

Решение: у каждого отзыва в Steam есть timestamp_created. Постраничная
выгрузка с filter=recent идёт по убыванию даты. Значит кривую «отзывов в
день» можно построить ретроспективно, а накопительный итог на любую
прошлую дату получить вычитанием из сегодняшнего total.

Итог: система стартует со 120 днями истории в первый же день, а не через
четыре месяца.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, timedelta

from .steam import SteamClient

log = logging.getLogger(__name__)


def reconstruct_history(
    client: SteamClient,
    appid: int,
    *,
    days: int = 120,
    max_reviews: int = 20000,
    today: date | None = None,
) -> list[dict]:
    """Список строк для game_snapshots за прошедшие `days` дней.

    Возвращает записи с source='backfill'. Уже существующие живые замеры
    перетирать нельзя — upsert должен идти с ignore_duplicates по (game_id, date)
    либо живой замер должен выигрывать (см. jobs/backfill.py).
    """
    today = today or date.today()
    cutoff = today - timedelta(days=days)

    summary = client.review_summary(appid)
    if summary is None or summary.total == 0:
        return []

    per_day_total: dict[date, int] = defaultdict(int)
    per_day_positive: dict[date, int] = defaultdict(int)
    scanned = 0

    for review in client.iter_reviews(appid, max_reviews=max_reviews, filter_="recent"):
        scanned += 1
        day = review.created_at.date()
        if day < cutoff:
            # filter=recent идёт по убыванию — дальше только старее
            break
        per_day_total[day] += 1
        if review.voted_up:
            per_day_positive[day] += 1

    if not per_day_total:
        return []

    # Идём назад от сегодняшнего накопительного итога.
    rows: list[dict] = []
    running_total = summary.total
    running_positive = summary.positive

    day = today
    while day >= cutoff:
        delta = per_day_total.get(day, 0)
        delta_positive = per_day_positive.get(day, 0)

        rows.append(
            {
                "date": day.isoformat(),
                "reviews_total": running_total,
                "reviews_positive": running_positive,
                "reviews_negative": running_total - running_positive,
                "positive_percent": (
                    round(100 * running_positive / running_total, 2)
                    if running_total
                    else None
                ),
                "reviews_delta_24h": delta,
                "source": "backfill",
            }
        )

        running_total -= delta
        running_positive -= delta_positive
        if running_total <= 0:
            break
        day -= timedelta(days=1)

    log.info(
        "backfill appid=%s: %s дней, просмотрено %s отзывов",
        appid,
        len(rows),
        scanned,
    )
    return rows


def is_backfillable(reviews_total: int | None, max_reviews: int) -> bool:
    """Стоит ли вообще пытаться.

    У игры на 300 000 отзывов полный проход упрётся в лимиты и займёт часы,
    а такие игры системе и не интересны — цель в маленьких быстрорастущих.
    """
    if reviews_total is None:
        return False
    return 0 < reviews_total <= max_reviews
