"""Тесты оценки «потянет ли это один человек».

Оценка идёт по всем играм сразу и попадает прямо в дашборд, поэтому её
ошибки не падают, а тихо двигают порядок в списке.
"""

import pytest

from gamescout.analysis import solo

CONFIG = {
    "weights": {"build": 0.35, "solo_fit": 0.30, "trend": 0.25, "quality": 0.10},
    "blockers": ["MMORPG", "Massively Multiplayer", "Open World"],
    "heavy": ["Multiplayer", "Co-op", "RPG", "3D", "Simulation"],
    "boosters": ["Singleplayer", "2D", "Puzzle", "Pixel Graphics", "Casual"],
}


# ---------------------------------------------------------------------------
# Подъёмность одному человеку
# ---------------------------------------------------------------------------


def test_blocker_tag_kills_solo_fit():
    # MMO не «сложнее на сколько-то» — оно просто не про одного разработчика.
    assert solo.solo_fit(["Indie", "MMORPG", "2D"], CONFIG) < 0.1


def test_heavy_tags_lower_but_do_not_kill():
    light = solo.solo_fit(["Singleplayer", "2D", "Puzzle"], CONFIG)
    heavy = solo.solo_fit(["Co-op", "Multiplayer", "3D"], CONFIG)
    assert light > heavy > 0.1


def test_missing_tags_are_neutral():
    # Тегов нет — это незнание, а не приговор.
    assert solo.solo_fit([], CONFIG) == 0.5


def test_tags_are_case_insensitive():
    assert solo.solo_fit(["mmorpg"], CONFIG) == solo.solo_fit(["MMORPG"], CONFIG)


# ---------------------------------------------------------------------------
# Простота паттерна
# ---------------------------------------------------------------------------


def test_build_takes_the_hardest_mechanic():
    # «Merge + процедурная генерация» — это не среднее между ними,
    # сложность определяет самая тяжёлая часть.
    assert solo.build_from_mechanics([9, 2]) == solo.build_from_mechanics([2])
    assert solo.build_from_mechanics([10]) == 1.0
    assert solo.build_from_mechanics([1]) == 0.0


def test_build_unknown_without_mechanics():
    assert solo.build_from_mechanics([]) is None
    assert solo.build_from_mechanics([None, None]) is None


# ---------------------------------------------------------------------------
# Тренд
# ---------------------------------------------------------------------------


def test_acceleration_lifts_and_lowers_trend():
    flat = solo.trend_component(0.5, None)
    rising = solo.trend_component(0.5, 0.8)
    fading = solo.trend_component(0.5, -0.8)
    assert fading < flat < rising


def test_trend_unknown_without_percentile():
    assert solo.trend_component(None, 0.5) is None


# ---------------------------------------------------------------------------
# Итог
# ---------------------------------------------------------------------------


def test_simple_singleplayer_beats_heavy_multiplayer():
    simple = solo.score_game(
        tags=["Singleplayer", "2D", "Puzzle"], build_priors=[9],
        velocity_pct=0.9, acceleration=0.3, positive_percent=95, config=CONFIG,
    )
    heavy = solo.score_game(
        tags=["Co-op", "Multiplayer", "3D"], build_priors=[3],
        velocity_pct=0.9, acceleration=0.3, positive_percent=95, config=CONFIG,
    )
    assert simple["solo_score"] > heavy["solo_score"]


def test_missing_component_does_not_zero_the_score():
    # У игры без тегов неизвестна простота — это не повод считать её сложной.
    known = solo.score_game(
        tags=["Singleplayer"], build_priors=[8],
        velocity_pct=0.6, acceleration=None, positive_percent=90, config=CONFIG,
    )
    unknown = solo.score_game(
        tags=["Singleplayer"], build_priors=[],
        velocity_pct=0.6, acceleration=None, positive_percent=90, config=CONFIG,
    )
    assert unknown["build_score"] is None
    assert unknown["solo_score"] == pytest.approx(known["solo_score"], abs=15)


def test_score_stays_in_range():
    best = solo.score_game(
        tags=["Singleplayer", "2D", "Puzzle", "Pixel Graphics", "Casual"],
        build_priors=[10], velocity_pct=1.0, acceleration=1.0,
        positive_percent=100, config=CONFIG,
    )
    worst = solo.score_game(
        tags=["MMORPG"], build_priors=[1], velocity_pct=0.0,
        acceleration=-1.0, positive_percent=0, config=CONFIG,
    )
    assert 0 <= worst["solo_score"] < best["solo_score"] <= 100
