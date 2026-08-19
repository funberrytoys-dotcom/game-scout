"""Тесты математики сигналов.

Это единственная часть системы, которую можно проверить без сети и без БД,
и одновременно та, где ошибка тише всего: неправильная формула не падает,
она просто каждый день выдаёт красивую чушь. Поэтому тесты обязательны.
"""

from datetime import date, timedelta

import pytest

from gamescout.analysis import competition, scoring, signals

D = date(2026, 8, 17)


# ---------------------------------------------------------------------------
# Дельты и скорости
# ---------------------------------------------------------------------------


def test_daily_deltas_simple():
    series = {D - timedelta(days=2): 1250, D - timedelta(days=1): 1710, D: 2440}
    deltas = signals.daily_deltas(series)
    assert deltas[D - timedelta(days=1)] == 460
    assert deltas[D] == 730


def test_daily_deltas_spreads_gaps():
    # Пропущенный запуск не должен давать ложный всплеск на следующий день.
    series = {D - timedelta(days=3): 100, D: 400}
    deltas = signals.daily_deltas(series)
    assert set(deltas.values()) == {100.0}
    assert len(deltas) == 3


def test_daily_deltas_handles_negative():
    # Счётчик отзывов может уменьшиться после чистки — не уходим в минус.
    series = {D - timedelta(days=1): 500, D: 480}
    assert signals.daily_deltas(series)[D] == 0


def test_velocity_and_acceleration():
    deltas = {D - timedelta(days=i): (10.0 if i >= 7 else 20.0) for i in range(14)}
    assert signals.velocity(deltas, D, 7) == pytest.approx(20.0)
    assert signals.acceleration(deltas, D, 7) == pytest.approx(1.0)


def test_velocity_does_not_penalise_a_game_younger_than_the_window():
    # Игра вышла вчера и набрала 168 отзывов. Это 168 в день, а не 24:
    # делить на семь дней, пяти из которых игры не существовало, значит
    # занижать именно свежие релизы — цель всей системы.
    assert signals.velocity({D: 168.0}, D, 7) == pytest.approx(168.0)
    assert signals.velocity({D: 60.0, D - timedelta(days=1): 40.0}, D, 7) == pytest.approx(50.0)


def test_velocity_unchanged_for_full_window():
    deltas = {D - timedelta(days=i): 10.0 for i in range(7)}
    assert signals.velocity(deltas, D, 7) == pytest.approx(10.0)


def test_velocity_counts_trailing_silence():
    # Ряд оборвался три дня назад: пустые дни в конце обязаны попасть
    # в знаменатель, иначе молчащая игра выглядит растущей.
    deltas = {D - timedelta(days=i): 70.0 for i in (4, 5, 6)}
    assert signals.velocity(deltas, D, 7) == pytest.approx(30.0)


def test_acceleration_none_on_tiny_base():
    # Деление на околоноль даёт бессмысленные тысячи процентов.
    deltas = {D: 50.0, D - timedelta(days=7): 0.0}
    assert signals.acceleration(deltas, D, 7) is None


# ---------------------------------------------------------------------------
# Нормировка
# ---------------------------------------------------------------------------


def test_percentile_ranks():
    ranks = signals.percentile_ranks({"a": 1, "b": 2, "c": 3})
    assert ranks["a"] == 0.0
    assert ranks["c"] == 1.0
    assert ranks["b"] == pytest.approx(0.5)


def test_percentile_ranks_ties_average():
    ranks = signals.percentile_ranks({"a": 5, "b": 5, "c": 9})
    assert ranks["a"] == ranks["b"]
    assert ranks["c"] > ranks["a"]


def test_percentile_ranks_keeps_none():
    ranks = signals.percentile_ranks({"a": 1, "b": None, "c": 3})
    assert ranks["b"] is None


# ---------------------------------------------------------------------------
# Шум малых чисел
# ---------------------------------------------------------------------------


def test_shrinkage_pulls_small_samples_harder():
    # Пример из исходного ТЗ: рост 2.65x на 61 упоминании.
    big = signals.shrink(observed=2.65, prior=1.0, n_observations=61, prior_weight=15)
    small = signals.shrink(observed=2.65, prior=1.0, n_observations=5, prior_weight=15)
    assert small < big < 2.65
    assert small < 1.5  # пятёрка наблюдений почти ничего не доказывает


def test_poisson_z_flags_noise():
    # 61 против базы 40 — меньше двух сигм, то есть неотличимо от шума.
    assert signals.poisson_z(61, 40) < 3.5
    assert signals.poisson_z(200, 40) > 20


def test_significance_requires_volume():
    thresholds = {
        "min_reddit_mentions_7d": 12,
        "min_steam_games_tracked": 2,
        "min_total_observations": 20,
    }
    assert not signals.is_significant(
        reddit_mentions_7d=3, steam_games_tracked=0,
        total_observations=5, thresholds=thresholds,
    )
    assert signals.is_significant(
        reddit_mentions_7d=30, steam_games_tracked=1,
        total_observations=40, thresholds=thresholds,
    )


# ---------------------------------------------------------------------------
# Аномалии
# ---------------------------------------------------------------------------


RULES = {
    "max_reviews_total": 10000,
    "min_velocity_7d": 25,
    "min_positive_percent": 80,
    "max_days_since_release": 45,
    "velocity_percentile": 0.95,
}


def test_small_fast_game_is_anomaly():
    hit, reason = signals.detect_anomaly(
        reviews_total=2100, velocity_7d=740, positive_percent=95,
        days_since_release=8, velocity_pct=0.99, rules=RULES,
    )
    assert hit and "2100" in reason


def test_big_slow_game_is_not_anomaly():
    hit, _ = signals.detect_anomaly(
        reviews_total=300000, velocity_7d=120, positive_percent=90,
        days_since_release=400, velocity_pct=0.7, rules=RULES,
    )
    assert not hit


# ---------------------------------------------------------------------------
# Скоринг
# ---------------------------------------------------------------------------


TREND_CFG = {
    "weights": {"steam": 0.45, "reddit": 0.35, "google": 0.20},
    "renormalize_on_missing": True,
}


def test_trend_score_renormalizes_without_google():
    with_google = scoring.trend_score(steam=1.0, reddit=1.0, google=1.0, config=TREND_CFG)
    without = scoring.trend_score(steam=1.0, reddit=1.0, google=None, config=TREND_CFG)
    # Выключённый контур не должен работать как штраф.
    assert with_google == without == 100.0


def test_trend_score_missing_is_not_zero():
    zeroed = scoring.trend_score(steam=0.8, reddit=0.8, google=0.0, config=TREND_CFG)
    missing = scoring.trend_score(steam=0.8, reddit=0.8, google=None, config=TREND_CFG)
    assert missing > zeroed


OPP_CFG = {
    "weights": {
        "trend": 0.30, "demand": 0.20, "buildability": 0.25,
        "headroom": 0.15, "differentiation": 0.10,
    }
}


def test_opportunity_score_range():
    score = scoring.opportunity_score(
        trend=100.0, demand=1.0, buildability=1.0,
        headroom=1.0, differentiation=1.0, config=OPP_CFG,
    )
    assert score == 100.0


def test_crowded_niche_scores_lower():
    free = scoring.opportunity_score(
        trend=80.0, demand=0.8, buildability=0.9,
        headroom=0.9, differentiation=0.7, config=OPP_CFG,
    )
    crowded = scoring.opportunity_score(
        trend=80.0, demand=0.8, buildability=0.9,
        headroom=0.1, differentiation=0.7, config=OPP_CFG,
    )
    assert free > crowded


def test_buildability_scale_inverted_correctly():
    assert scoring.buildability_to_unit(10) == 1.0
    assert scoring.buildability_to_unit(1) == 0.0


# ---------------------------------------------------------------------------
# Конкуренция
# ---------------------------------------------------------------------------


def test_crowded_niche_has_high_saturation():
    crowded = competition.saturation(
        releases_90d=45, median_reviews_90d=400, top_reviews_90d=9000
    )
    empty = competition.saturation(
        releases_90d=2, median_reviews_90d=20, top_reviews_90d=60
    )
    assert crowded > empty
    assert 0 <= empty <= crowded <= 1


def test_many_dead_releases_is_not_saturation():
    # Много релизов, но все с нулём отзывов — ниша не занята, она мёртвая.
    dead = competition.saturation(releases_90d=40, median_reviews_90d=3, top_reviews_90d=15)
    alive = competition.saturation(releases_90d=40, median_reviews_90d=600, top_reviews_90d=20000)
    assert dead < alive


def test_headroom_is_inverse():
    assert competition.headroom(0.25) == 0.75
    assert competition.headroom(None) is None


# ---------------------------------------------------------------------------
# Статусы
# ---------------------------------------------------------------------------


THRESHOLDS = {
    "watch": 40, "rising": 60, "strong": 75, "hot": 85,
    "declining_drop_from_peak": 0.25,
}


def test_status_ladder():
    assert signals.status_from_score(90, thresholds=THRESHOLDS) == "hot"
    assert signals.status_from_score(78, thresholds=THRESHOLDS) == "strong"
    assert signals.status_from_score(20, thresholds=THRESHOLDS) == "dead"


def test_declining_measured_from_own_peak():
    # 70 после пика 95 — выдыхается, хотя абсолют выглядит прилично.
    assert signals.status_from_score(70, history=[95, 90, 80], thresholds=THRESHOLDS) == "declining"
    # 70 без высокого пика — просто rising.
    assert signals.status_from_score(70, history=[60, 65, 68], thresholds=THRESHOLDS) == "rising"


def test_rising_streak():
    assert signals.rising_streak([10, 20, 30, 40]) == 3
    assert signals.rising_streak([10, 20, 5, 30]) == 1


def test_blend_respects_coverage_floor():
    """Пол покрытия: мало данных — нет балла.

    Перенормировка честна, пока присутствует существенная доля веса.
    Когда из четырёх компонент осталась одна, балл несравним с посчитанным
    по всем четырём, и в общем списке наверх выходит наименее известная игра.
    """
    weights = {"a": 0.4, "b": 0.3, "c": 0.2, "d": 0.1}
    only_one = {"a": None, "b": None, "c": None, "d": 1.0}
    assert scoring.blend(only_one, weights) == pytest.approx(1.0)
    assert scoring.blend(only_one, weights, min_coverage=0.5) is None

    enough = {"a": 0.5, "b": 0.5, "c": None, "d": None}
    assert scoring.blend(enough, weights, min_coverage=0.5) == pytest.approx(0.5)
