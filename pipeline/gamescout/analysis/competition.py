"""Насыщение ниши.

Самый недооценённый сигнал: «bug collecting растёт» ничего не стоит, если
за 90 дней в нише вышло 40 игр и все они собрали по 30 отзывов. Возможность
= растущий спрос ПРИ низком предложении.

Данные берутся из уже собранных Steam-снимков, отдельный источник не нужен —
поэтому контур бесплатный и должен быть включён всегда.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence

from .signals import clamp, log_scale


def saturation(
    *,
    releases_90d: int,
    median_reviews_90d: float | None,
    top_reviews_90d: int | None,
    releases_ceiling: int = 60,
) -> float:
    """0..1, где 1 = ниша забита.

    Две составляющие:
      * сколько игр выходит (плотность предложения);
      * насколько успешны те, что вышли — если много релизов и все с нулём
        отзывов, ниша не «занята», она мёртвая, и это ДРУГОЙ сигнал.
        Забита ниша тогда, когда релизов много И они собирают отзывы.
    """
    density = log_scale(releases_90d, releases_ceiling)
    if median_reviews_90d is None or releases_90d == 0:
        return round(density, 4)

    # Успешность когорты: если медиана высокая — в нишу уже пришли те,
    # кто умеет. Потолок 500 отзывов за 90 дней — крепкий инди-результат.
    success = log_scale(median_reviews_90d, 500)

    # Один хит при мёртвой медиане — ниша НЕ насыщена, там просто был
    # один выстрел. Такое не должно штрафовать.
    return round(clamp(0.65 * density + 0.35 * success), 4)


def headroom(saturation_value: float | None) -> float | None:
    """Свобода ниши — то, что идёт в OpportunityScore."""
    if saturation_value is None:
        return None
    return round(1.0 - saturation_value, 4)


def cohort_stats(review_counts: Sequence[int]) -> tuple[float | None, int | None]:
    """Медиана и максимум отзывов по когорте релизов ниши."""
    values = [c for c in review_counts if c is not None]
    if not values:
        return None, None
    return float(statistics.median(values)), max(values)
