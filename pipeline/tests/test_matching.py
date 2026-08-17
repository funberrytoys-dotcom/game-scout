"""Тесты сопоставления постов с таксономией.

Точность здесь важнее полноты: ложное срабатывание не видно никогда — оно
просто равномерно подмешивает шум в динамику упоминаний, и механика годами
выглядит живее, чем есть.
"""

from gamescout.analysis import matching

TAXONOMY = [
    {"id": 1, "slug": "merge", "label": "Merge", "aliases": ["merge game", "drop and merge", "suika like"]},
    {"id": 2, "slug": "bullet-heaven", "label": "Bullet heaven / Survivor-like", "aliases": ["vampire survivors like", "auto shooter"]},
    {"id": 3, "slug": "match3", "label": "Match-3", "aliases": ["match three"]},
    {"id": 4, "slug": "clicker", "label": "Clicker", "aliases": ["tap game"]},
]

MATCHERS = matching.build_matchers(TAXONOMY)


def test_multiword_alias_matches():
    assert matching.match_text("looking for a good merge game on steam", MATCHERS) == {1}


def test_short_common_word_is_not_a_mention():
    """«merge» само по себе — это ещё и мердж веток в r/gamedev.

    Одно слово из пяти букв даёт ложных срабатываний больше, чем настоящих
    упоминаний, поэтому такие термины в матчинг не берутся вовсе.
    """
    assert matching.match_text("how do I merge two branches in git", MATCHERS) == set()


def test_punctuation_does_not_break_the_match():
    assert matching.match_text("any good match-3 games?", MATCHERS) == {3}
    assert matching.match_text("any good match three games?", MATCHERS) == {3}


def test_word_boundaries_are_respected():
    assert matching.match_text("clicker games are relaxing", MATCHERS) == {4}
    assert matching.match_text("clickerish nonsense", MATCHERS) == set()


def test_label_with_slash_matches_either_half():
    assert matching.match_text("this is a solid survivor like", MATCHERS) == {2}


def test_match_posts_keys_by_internal_id():
    posts = [
        {"id": 11, "title": "recommend me a merge game", "body": ""},
        {"id": 12, "title": "unrelated post about pixel art", "body": ""},
    ]
    assert matching.match_posts(posts, MATCHERS) == {11: {1}}


def test_empty_text_matches_nothing():
    assert matching.match_text("", MATCHERS) == set()
