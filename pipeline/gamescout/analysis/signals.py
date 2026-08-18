"""Чистая математика сигналов.

Ни одна функция здесь не ходит в сеть и в БД — поэтому всё покрывается
тестами (tests/test_signals.py). Если правишь формулу, правь и тест.

Главные идеи:
  * абсолютные величины несопоставимы между жанрами и датами → перцентиль
    внутри когорты дня;
  * проценты роста на малых числах — шум → усадка к среднему;
  * ускорение важнее скорости, скорость важнее абсолюта.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta

# ---------------------------------------------------------------------------
# Дельты и скорости
# ---------------------------------------------------------------------------


def daily_deltas(series: Mapping[date, int]) -> dict[date, float]:
    """Из накопительного ряда (всего отзывов на дату) — прирост за сутки.

    Пропуски в датах распределяются равномерно: если между замерами прошло
    3 дня и набежало 300 отзывов, каждому дню достаётся 100. Иначе один
    пропущенный запуск пайплайна даёт ложный «всплеск» на следующий день.
    """
    if len(series) < 2:
        return {}
    days = sorted(series)
    out: dict[date, float] = {}
    for prev_day, day in zip(days, days[1:], strict=False):
        gap = (day - prev_day).days
        if gap <= 0:
            continue
        diff = series[day] - series[prev_day]
        # Счётчик отзывов может уменьшиться (удаления, ревью-бомбинг-чистки).
        per_day = max(diff, 0) / gap
        for i in range(1, gap + 1):
            out[prev_day + timedelta(days=i)] = per_day
    return out


def velocity(deltas: Mapping[date, float], as_of: date, window: int) -> float | None:
    """Среднесуточная скорость за `window` дней, заканчивая `as_of` включительно.

    Знаменатель — не длина окна, а число дней, за которые данные вообще
    существуют. Игра, вышедшая вчера и набравшая 168 отзывов, идёт со
    скоростью 168 в день, а не 24: делить на семь дней, пяти из которых
    игра ещё не существовала, значит систематически занижать самые свежие
    релизы — то есть ровно те, ради которых система и работает.

    Для игры с полной историей поведение прежнее: окно покрыто целиком,
    знаменатель совпадает с `window`.
    """
    start = as_of - timedelta(days=window - 1)
    points = {d: v for d, v in deltas.items() if start <= d <= as_of}
    if not points:
        return None
    # Считаем от первого дня с данными до as_of: если ряд оборвался раньше
    # as_of, пустые дни в конце всё равно попадут в знаменатель и честно
    # опустят скорость.
    covered = (as_of - min(points)).days + 1
    return sum(points.values()) / covered


def acceleration(
    deltas: Mapping[date, float], as_of: date, window: int = 7
) -> float | None:
    """Относительное изменение скорости: v(текущее окно) / v(предыдущее) - 1.

    Возвращает None, если предыдущее окно пустое или околонулевое —
    деление на почти ноль даёт бессмысленные тысячи процентов.
    """
    current = velocity(deltas, as_of, window)
    previous = velocity(deltas, as_of - timedelta(days=window), window)
    if current is None or previous is None:
        return None
    if previous < 1.0:
        return None
    return current / previous - 1.0


# ---------------------------------------------------------------------------
# Нормировка
# ---------------------------------------------------------------------------


def percentile_ranks(values: Mapping[str, float | None]) -> dict[str, float | None]:
    """Перцентиль каждого значения внутри когорты. 0..1, связки усредняются.

    Это то, чего не хватало исходной формуле: «40% Steam Signal» имеет смысл
    только если Steam Signal приведён к сопоставимой шкале.
    """
    known = {k: v for k, v in values.items() if v is not None}
    if not known:
        return {k: None for k in values}
    if len(known) == 1:
        only = next(iter(known))
        return {k: (0.5 if k == only else None) for k in values}

    ordered = sorted(known.items(), key=lambda kv: kv[1])
    n = len(ordered)
    ranks: dict[str, float] = {}
    i = 0
    while i < n:
        j = i
        while j + 1 < n and ordered[j + 1][1] == ordered[i][1]:
            j += 1
        # средний ранг для связки
        avg_rank = (i + j) / 2
        for k in range(i, j + 1):
            ranks[ordered[k][0]] = avg_rank / (n - 1)
        i = j + 1
    return {k: ranks.get(k) for k in values}


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def log_scale(value: float, ceiling: float) -> float:
    """Логарифмическое сжатие в 0..1. Для счётчиков с длинным хвостом."""
    if value <= 0:
        return 0.0
    return clamp(math.log1p(value) / math.log1p(ceiling))


# ---------------------------------------------------------------------------
# Шум малых чисел
# ---------------------------------------------------------------------------


def shrink(
    observed: float, prior: float, n_observations: int, prior_weight: float
) -> float:
    """Усадка наблюдения к среднему.

    Пример из исходного ТЗ: 61 упоминание против 23 за прошлую неделю даёт
    «рост 2.65x». На таких числах это пуассоновский шум: при истинной
    интенсивности ~40 в неделю разброс 23..61 совершенно обычен.

    При n=61 и prior_weight=15 наблюдаемый рост тянется к среднему на ~20%,
    при n=5 — на ~75%. Крупные механики почти не двигаются, мелкие перестают
    выигрывать конкурс за счёт случайности.
    """
    if n_observations <= 0:
        return prior
    total = n_observations + prior_weight
    return (n_observations * observed + prior_weight * prior) / total


def poisson_z(current: float, baseline: float) -> float | None:
    """Грубая проверка «а не шум ли это».

    Для счётчиков разброс ≈ sqrt(baseline). z ниже 2 — рост неотличим
    от случайного колебания, каким бы красивым ни был процент.
    """
    if baseline <= 0:
        return None
    return (current - baseline) / math.sqrt(baseline)


def is_significant(
    *,
    reddit_mentions_7d: int,
    steam_games_tracked: int,
    total_observations: int,
    thresholds: Mapping[str, int],
) -> bool:
    return (
        reddit_mentions_7d >= thresholds.get("min_reddit_mentions_7d", 12)
        or steam_games_tracked >= thresholds.get("min_steam_games_tracked", 2)
    ) and total_observations >= thresholds.get("min_total_observations", 20)


# ---------------------------------------------------------------------------
# Аномалии Steam
# ---------------------------------------------------------------------------


def detect_anomaly(
    *,
    reviews_total: int | None,
    velocity_7d: float | None,
    positive_percent: float | None,
    days_since_release: int | None,
    velocity_pct: float | None,
    rules: Mapping[str, float],
) -> tuple[bool, str | None]:
    """Маленькая игра с аномальным ростом — основная цель системы.

    Игра на 300 000 отзывов и +120/день системе не интересна: её уже видели
    все. Интересна игра на 2 000 отзывов и +740/день.
    """
    if reviews_total is None or velocity_7d is None:
        return False, None
    if reviews_total > rules.get("max_reviews_total", 10000):
        return False, None
    if days_since_release is not None and days_since_release > rules.get(
        "max_days_since_release", 45
    ):
        return False, None
    if positive_percent is not None and positive_percent < rules.get(
        "min_positive_percent", 80
    ):
        return False, None

    reasons: list[str] = []
    if velocity_7d >= rules.get("min_velocity_7d", 25):
        reasons.append(f"velocity_7d={velocity_7d:.0f}/день")
    if velocity_pct is not None and velocity_pct >= rules.get(
        "velocity_percentile", 0.95
    ):
        reasons.append(f"top {(1 - velocity_pct) * 100:.0f}% когорты дня")

    if not reasons:
        return False, None
    return True, (
        f"{reviews_total} отзывов, " + ", ".join(reasons)
    )


# ---------------------------------------------------------------------------
# Статусы
# ---------------------------------------------------------------------------


def status_from_score(
    score: float,
    *,
    history: Sequence[float] = (),
    thresholds: Mapping[str, float],
) -> str:
    """Статус механики.

    DECLINING определяется не абсолютом, а падением от собственного пика —
    механика на 70 после 95 гораздо интереснее (как сигнал выдыхания),
    чем механика, которая всегда была на 70.
    """
    if history:
        peak = max(history)
        drop = thresholds.get("declining_drop_from_peak", 0.25)
        if peak > 0 and score < peak * (1 - drop):
            return "declining"

    if score >= thresholds.get("hot", 85):
        return "hot"
    if score >= thresholds.get("strong", 75):
        return "strong"
    if score >= thresholds.get("rising", 60):
        return "rising"
    if score >= thresholds.get("watch", 40):
        return "watch"
    return "dead"


def decision_from_score(score: float, thresholds: Mapping[str, float]) -> str:
    if score >= thresholds.get("prototype", 82):
        return "prototype"
    if score >= thresholds.get("research", 70):
        return "research"
    if score >= thresholds.get("watch", 55):
        return "watch"
    return "ignore"


def rising_streak(history: Sequence[float]) -> int:
    """Сколько дней подряд score растёт. Однодневный всплеск — почти всегда шум."""
    streak = 0
    for prev, cur in zip(history, history[1:], strict=False):
        if cur > prev:
            streak += 1
        else:
            streak = 0
    return streak


def mean(values: Iterable[float]) -> float:
    items = list(values)
    return sum(items) / len(items) if items else 0.0
