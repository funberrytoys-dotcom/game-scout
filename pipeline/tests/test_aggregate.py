"""Тесты склейки сырых строк в строки стадий.

Ошибка здесь так же тиха, как ошибка в формуле: стадия отработает, запишет
правдоподобные числа, и понять, что перцентиль считался не по той когорте
или что бэкфилл затёр живой замер, будет уже не по чему.
"""

from datetime import date, timedelta

import pytest

from gamescout.analysis import aggregate as agg
from gamescout.analysis.aggregate import MechanicInput, MentionWindow, NicheGame

D = date(2026, 8, 17)

RULES = {
    "max_reviews_total": 10000,
    "min_velocity_7d": 25,
    "min_positive_percent": 80,
    "max_days_since_release": 45,
    "velocity_percentile": 0.95,
}

SCORING = {
    "trend": {
        "weights": {"steam": 0.45, "reddit": 0.35, "google": 0.20},
        "renormalize_on_missing": True,
    },
    "opportunity": {
        "weights": {
            "trend": 0.30,
            "demand": 0.20,
            "buildability": 0.25,
            "headroom": 0.15,
            "differentiation": 0.10,
        }
    },
    "significance": {
        "min_reddit_mentions_7d": 12,
        "min_steam_games_tracked": 2,
        "min_total_observations": 20,
        "shrinkage_prior_weight": 15,
        "min_consecutive_days_rising": 2,
    },
    "status_thresholds": {
        "watch": 40,
        "rising": 60,
        "strong": 75,
        "hot": 85,
        "declining_drop_from_peak": 0.25,
    },
    "decision_thresholds": {"ignore": 0, "watch": 55, "research": 70, "prototype": 82},
}


def _snapshots(game_id: int, start_total: int, per_day: int, days: int = 30, positive=95):
    """Ровный рост на per_day отзывов в день, заканчивая сегодняшним днём."""
    return [
        {
            "game_id": game_id,
            "date": (D - timedelta(days=i)).isoformat(),
            "reviews_total": start_total + per_day * (days - i),
            "positive_percent": positive,
        }
        for i in range(days, -1, -1)
    ]


# ---------------------------------------------------------------------------
# Сигналы по играм
# ---------------------------------------------------------------------------


def test_game_signal_rows_counts_velocity():
    rows = agg.game_signal_rows(
        today=D,
        snapshots=_snapshots(1, 100, 40),
        release_dates={1: D - timedelta(days=10)},
        rules=RULES,
    )
    assert len(rows) == 1
    assert rows[0]["velocity_7d"] == pytest.approx(40.0)
    assert rows[0]["days_since_release"] == 10
    assert rows[0]["date"] == D.isoformat()


def test_game_signal_rows_ignores_games_without_today():
    """Нет замера за сегодня — нет строки за сегодня.

    Досчитывать вчерашней скоростью нельзя: молчащая игра выглядела бы
    растущей ровно столько, сколько длится сбой сбора.
    """
    stale = [
        {
            "game_id": 2,
            "date": (D - timedelta(days=i)).isoformat(),
            "reviews_total": 500 + i,
            "positive_percent": 90,
        }
        for i in range(3, 20)
    ]
    rows = agg.game_signal_rows(
        today=D, snapshots=stale, release_dates={2: D}, rules=RULES
    )
    assert rows == []


def test_percentiles_are_computed_inside_the_day_cohort():
    snapshots = _snapshots(1, 100, 40) + _snapshots(2, 100, 5) + _snapshots(3, 100, 1)
    rows = agg.game_signal_rows(
        today=D,
        snapshots=snapshots,
        release_dates={1: D - timedelta(days=5), 2: D - timedelta(days=5), 3: D},
        rules=RULES,
    )
    by_id = {r["game_id"]: r for r in rows}
    assert by_id[1]["velocity_pct"] == 1.0
    assert by_id[3]["velocity_pct"] == 0.0


def test_small_fast_game_flagged_as_anomaly():
    snapshots = _snapshots(1, 300, 60) + _snapshots(2, 300, 2)
    rows = agg.game_signal_rows(
        today=D,
        snapshots=snapshots,
        release_dates={1: D - timedelta(days=12), 2: D - timedelta(days=12)},
        rules=RULES,
    )
    by_id = {r["game_id"]: r for r in rows}
    assert by_id[1]["is_anomaly"] is True
    assert "velocity_7d" in by_id[1]["anomaly_reason"]
    assert by_id[2]["is_anomaly"] is False


def test_old_game_is_not_anomaly_however_fast():
    rows = agg.game_signal_rows(
        today=D,
        snapshots=_snapshots(1, 300, 900),
        release_dates={1: D - timedelta(days=400)},
        rules=RULES,
    )
    assert rows[0]["is_anomaly"] is False


# ---------------------------------------------------------------------------
# Конкуренция
# ---------------------------------------------------------------------------


def test_competition_rows_separate_crowded_from_rare():
    crowded = [
        NicheGame(release_date=D - timedelta(days=i * 2), reviews_total=400)
        for i in range(1, 40)
    ]
    rare = [
        NicheGame(release_date=D - timedelta(days=30), reviews_total=25),
        NicheGame(release_date=D - timedelta(days=200), reviews_total=60),
    ]
    rows = {
        r["taxonomy_id"]: r
        for r in agg.competition_rows(
            today=D, games_by_mechanic={1: crowded, 2: rare}
        )
    }
    assert rows[1]["saturation"] > rows[2]["saturation"]
    # Релиз двухсотдневной давности не входит в квартальную когорту.
    assert rows[2]["releases_90d"] == 1
    assert rows[2]["releases_365d"] == 2


# ---------------------------------------------------------------------------
# Упоминания
# ---------------------------------------------------------------------------


def _post(post_id: int, days_ago: int, *, demand: bool = False):
    return {
        "id": post_id,
        "created_at_utc": (D - timedelta(days=days_ago)).isoformat() + "T12:00:00+00:00",
        "is_demand": demand,
    }


def test_mention_windows_split_current_and_previous_week():
    posts = [_post(1, 0, demand=True), _post(2, 3), _post(3, 9), _post(4, 40)]
    tags = {1: {7}, 2: {7}, 3: {7}, 4: {7}}
    windows = agg.mention_windows(today=D, posts=posts, tags=tags)

    window = windows[7]
    assert window.last_24h == 1
    assert window.last_7d == 2
    assert window.prev_7d == 1
    assert window.demand_7d == 1
    # Пост сорокадневной давности не попадает даже в тридцатидневное окно.
    assert window.last_30d == 3


def test_mention_growth_survives_empty_base():
    assert agg.mention_growth(MentionWindow(last_7d=8, prev_7d=0)) == 8.0
    assert agg.mention_growth(MentionWindow()) is None


# ---------------------------------------------------------------------------
# Статусы и баллы механик
# ---------------------------------------------------------------------------


def test_trailing_days_counts_only_the_tail():
    assert agg.trailing_days_at_or_above([70, 70, 70], 60) == 3
    assert agg.trailing_days_at_or_above([70, 30, 70], 60) == 1
    assert agg.trailing_days_at_or_above([70, 70, 30], 60) == 0


def test_one_day_spike_is_not_rising_yet():
    thresholds = SCORING["status_thresholds"]
    # Вчера было 20, сегодня 70 — это ещё не тренд.
    assert (
        agg.mechanic_status(
            70.0, history=[20.0, 20.0], thresholds=thresholds, min_consecutive_days=2
        )
        == "watch"
    )
    # Держится второй день — уже тренд.
    assert (
        agg.mechanic_status(
            70.0, history=[20.0, 65.0], thresholds=thresholds, min_consecutive_days=2
        )
        == "rising"
    )
    # Истории нет вовсе — статус «new», а не выдуманный рост.
    assert (
        agg.mechanic_status(
            70.0, history=[], thresholds=thresholds, min_consecutive_days=2
        )
        == "new"
    )


def test_stable_high_score_is_not_demoted_as_a_spike():
    """Ровные 88 третий день — это не всплеск, хотя роста сегодня нет."""
    assert (
        agg.mechanic_status(
            88.0,
            history=[88.0, 88.0, 88.0],
            thresholds=SCORING["status_thresholds"],
            min_consecutive_days=2,
        )
        == "hot"
    )


def _mechanic(taxonomy_id, *, mentions_7d, prev_7d, velocity=None, games=0, history=()):
    return MechanicInput(
        taxonomy_id=taxonomy_id,
        slug=f"m{taxonomy_id}",
        games_n=games,
        mean_velocity=velocity,
        mentions=MentionWindow(
            last_7d=mentions_7d,
            prev_7d=prev_7d,
            last_30d=mentions_7d + prev_7d,
            demand_7d=0,
        ),
        history=history,
    )


def test_same_growth_with_more_volume_scores_higher():
    """Тот же рост x2.65 на 61 упоминании весит больше, чем на пяти.

    Ровно тот случай из исходного ТЗ, ради которого добавлена усадка:
    без неё обе механики получают одинаковый «рост 2.65x».
    """
    items = [
        _mechanic(1, mentions_7d=61, prev_7d=23),
        _mechanic(2, mentions_7d=5, prev_7d=2),
        _mechanic(3, mentions_7d=30, prev_7d=30),
        _mechanic(4, mentions_7d=12, prev_7d=12),
    ]
    rows = {r["taxonomy_id"]: r for r in agg.mechanic_score_rows(
        today=D, items=items, scoring_cfg=SCORING
    )}
    assert rows[1]["reddit_score"] > rows[2]["reddit_score"]


def test_google_component_stays_none_and_does_not_penalise():
    rows = agg.mechanic_score_rows(
        today=D,
        items=[
            _mechanic(1, mentions_7d=40, prev_7d=10, velocity=80.0, games=4),
            _mechanic(2, mentions_7d=5, prev_7d=20, velocity=1.0, games=1),
        ],
        scoring_cfg=SCORING,
    )
    top = next(r for r in rows if r["taxonomy_id"] == 1)
    assert top["google_score"] is None
    # Выключённый контур не должен работать штрафом: у лидера когорты
    # по обеим живым компонентам балл обязан быть максимальным.
    assert top["trend_score"] == 100.0


def test_low_volume_mechanic_is_marked_insignificant():
    rows = agg.mechanic_score_rows(
        today=D,
        items=[_mechanic(1, mentions_7d=3, prev_7d=1, games=0)],
        scoring_cfg=SCORING,
    )
    assert rows[0]["is_significant"] is False
    assert "мало данных" in rows[0]["notes"]


# ---------------------------------------------------------------------------
# Возможности
# ---------------------------------------------------------------------------


def test_demand_unit_combines_posts_and_reviews():
    only_posts = agg.demand_unit(demand_posts_7d=10, unmet_need_strength=None)
    both = agg.demand_unit(demand_posts_7d=10, unmet_need_strength=1.0)
    assert both > only_posts
    assert agg.demand_unit(demand_posts_7d=None, unmet_need_strength=None) is None


def test_prototype_is_capped_when_weekly_slot_is_spent():
    kwargs = dict(
        trend=95.0,
        demand=0.9,
        buildability=1.0,
        headroom=0.9,
        differentiation=0.9,
        scoring_cfg=SCORING,
    )
    assert agg.score_opportunity(**kwargs, prototype_slots_left=1)["decision"] == "prototype"
    assert agg.score_opportunity(**kwargs, prototype_slots_left=0)["decision"] == "research"


def test_missing_component_does_not_zero_the_score():
    with_all = agg.score_opportunity(
        trend=80.0, demand=0.8, buildability=0.8, headroom=0.8,
        differentiation=0.8, scoring_cfg=SCORING,
    )
    without = agg.score_opportunity(
        trend=80.0, demand=0.8, buildability=0.8, headroom=0.8,
        differentiation=None, scoring_cfg=SCORING,
    )
    assert without["score"] == pytest.approx(with_all["score"], abs=0.5)


def test_cap_decision_does_not_upgrade():
    assert agg.cap_decision("watch", "research") == "watch"
    assert agg.cap_decision("prototype", "research") == "research"


# ---------------------------------------------------------------------------
# Прогнозы
# ---------------------------------------------------------------------------


def test_observable_resolves_against_external_fact():
    observable = {"metric": "new_games_with_1000_reviews", "op": ">=", "value": 2}
    assert agg.evaluate_observable(observable, 3) == "correct"
    assert agg.evaluate_observable(observable, 1) == "wrong"
    # Нечего наблюдать — не «wrong», а «не проверить»: иначе точность
    # прогнозов начнёт зависеть от сбоев сбора данных.
    assert agg.evaluate_observable(observable, None) == "unresolvable"


def test_growth_target_never_degenerates_to_zero():
    assert agg.growth_target(0) == 2
    assert agg.growth_target(10) > 10


# ---------------------------------------------------------------------------
# Бэкфилл
# ---------------------------------------------------------------------------


def test_live_snapshot_is_never_overwritten_by_backfill():
    rows = [
        {"date": "2026-08-17", "reviews_total": 900, "source": "backfill"},
        {"date": "2026-08-16", "reviews_total": 870, "source": "backfill"},
    ]
    kept = agg.drop_live_dates(rows, ["2026-08-17"])
    assert [r["date"] for r in kept] == ["2026-08-16"]
