"""Тесты стадий на поддельной БД.

Стадии, которым не нужны ни сеть, ни модель (signals, competition,
mechanic_scores), проверяются целиком: имена колонок, ключи upsert,
идемпотентность по дате. Без этого «контракт с БД» проверяется только
живым прогоном, а он бывает раз в сутки.
"""

from datetime import date, timedelta
from typing import ClassVar

import pytest

from gamescout.jobs import daily

D = date(2026, 8, 17)


class FakeDB:
    """Минимальный слой вместо Supabase: список словарей на таблицу."""

    def __init__(self, tables: dict[str, list[dict]] | None = None) -> None:
        self.tables = {k: [dict(r) for r in v] for k, v in (tables or {}).items()}
        self.written: dict[str, list[dict]] = {}
        self.deleted: dict[str, list] = {}

    def select_all(
        self,
        table,
        columns="*",
        *,
        filters=None,
        gte=None,
        lte=None,
        is_=None,
        order=None,
        desc=False,
        limit=None,
    ):
        rows = [dict(r) for r in self.tables.get(table, [])]
        for key, value in (filters or {}).items():
            if isinstance(value, (list, tuple, set)):
                rows = [r for r in rows if r.get(key) in value]
            else:
                rows = [r for r in rows if r.get(key) == value]
        for key, value in (gte or {}).items():
            rows = [r for r in rows if str(r.get(key)) >= str(value)]
        for key, value in (lte or {}).items():
            rows = [r for r in rows if str(r.get(key)) <= str(value)]
        if order:
            rows.sort(key=lambda r: (r.get(order) is None, r.get(order)), reverse=desc)
        return rows[:limit] if limit else rows

    def upsert(self, table, rows, on_conflict):
        self.written.setdefault(table, []).extend(dict(r) for r in rows)
        keys = on_conflict.split(",")
        store = self.tables.setdefault(table, [])
        for row in rows:
            existing = next(
                (r for r in store if all(r.get(k) == row.get(k) for k in keys)), None
            )
            if existing:
                existing.update(row)
            else:
                fresh = dict(row)
                # Настоящий Postgres выдаёт id сам. Без этого тест проверял бы
                # не тот сценарий, что бывает в жизни.
                if "id" not in fresh:
                    used = [int(r["id"]) for r in store if isinstance(r.get("id"), int)]
                    fresh["id"] = (max(used) + 1) if used else 1
                store.append(fresh)
        return len(rows)

    def upsert_returning(self, table, rows, on_conflict):
        self.upsert(table, rows, on_conflict)
        return [dict(r, id=i + 1) for i, r in enumerate(rows)]

    def insert_rows(self, table, rows):
        self.written.setdefault(table, []).extend(dict(r) for r in rows)
        self.tables.setdefault(table, []).extend(dict(r) for r in rows)
        return list(rows)

    def delete_ids(self, table, column, ids):
        self.deleted.setdefault(table, []).extend(ids)
        self.tables[table] = [
            r for r in self.tables.get(table, []) if r.get(column) not in ids
        ]
        return len(ids)

    # Обновления и удаления идут напрямую через клиента — повторяем цепочку.
    def client(self):
        return self

    def table(self, name):
        self._table = name
        self._mode = None
        self._payload = None
        self._conditions = []
        return self

    def update(self, payload):
        self._mode = "update"
        self._payload = payload
        return self

    def delete(self):
        self._mode = "delete"
        return self

    def eq(self, column, value):
        self._conditions.append((column, lambda v, value=value: v == value))
        return self

    def in_(self, column, values):
        self._conditions.append((column, lambda v, values=list(values): v in values))
        return self

    def _matches(self, row):
        return all(check(row.get(column)) for column, check in self._conditions)

    def execute(self):
        rows = self.tables.get(self._table, [])
        if self._mode == "delete":
            self.tables[self._table] = [r for r in rows if not self._matches(r)]
        else:
            for row in rows:
                if self._matches(row):
                    row.update(self._payload)
        return self


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(daily, "select_all", fake.select_all)
    monkeypatch.setattr(daily, "upsert", fake.upsert)
    monkeypatch.setattr(daily, "upsert_returning", fake.upsert_returning)
    monkeypatch.setattr(daily, "insert_rows", fake.insert_rows)
    monkeypatch.setattr(daily, "delete_ids", fake.delete_ids)
    monkeypatch.setattr(daily, "client", fake.client)
    # Ни одна из проверяемых стадий не должна создавать клиента Anthropic:
    # если создаст — тест упадёт на отсутствующем ключе, и это правильно.
    monkeypatch.setattr(daily, "_llm", lambda: None)
    return fake


def _snapshots(game_id, per_day, days=30, start=200):
    return [
        {
            "game_id": game_id,
            "date": (D - timedelta(days=i)).isoformat(),
            "reviews_total": start + per_day * (days - i),
            "positive_percent": 94,
            "source": "live",
        }
        for i in range(days, -1, -1)
    ]


# ---------------------------------------------------------------------------
# signals
# ---------------------------------------------------------------------------


def test_stage_signals_writes_signals_and_finds_anomaly(db):
    db.tables["game_snapshots"] = _snapshots(1, 90) + _snapshots(2, 1)
    db.tables["games"] = [
        {"id": 1, "release_date": (D - timedelta(days=9)).isoformat()},
        {"id": 2, "release_date": (D - timedelta(days=9)).isoformat()},
    ]

    stats = daily.stage_signals(D)

    assert stats["games"] == 2
    assert stats["anomalies"] == 1
    rows = {r["game_id"]: r for r in db.written["game_signals"]}
    assert rows[1]["is_anomaly"] is True
    assert rows[1]["velocity_7d"] == pytest.approx(90.0)
    assert rows[2]["is_anomaly"] is False


def test_stage_signals_writes_only_known_columns(db):
    """Каждый ключ строки обязан быть колонкой game_signals.

    Поддельная БД принимает что угодно, настоящая — нет: лишний ключ роняет
    всю стадию на PGRST204 уже в проде. Список ниже сверен с миграциями.
    """
    columns = {
        "game_id", "date", "velocity_24h", "velocity_7d", "velocity_28d",
        "acceleration", "rating_change_7d", "rank_change_7d",
        "days_since_release", "velocity_pct", "acceleration_pct",
        "is_anomaly", "anomaly_reason",
        # 0005 и 0006
        "build_score", "solo_fit_score", "solo_score", "trend_score",
    }

    db.tables["game_snapshots"] = _snapshots(1, 40)
    db.tables["games"] = [
        {"id": 1, "release_date": (D - timedelta(days=5)).isoformat(),
         "steam_tags": ["Singleplayer", "2D", "Puzzle"]}
    ]
    db.tables["taxonomy"] = [
        {"id": 10, "slug": "merge", "kind": "mechanic", "active": True,
         "label": "Merge", "aliases": ["merge game"], "build_prior": 9}
    ]

    daily.stage_signals(D)

    written = db.written["game_signals"][0]
    assert set(written) <= columns, f"лишние ключи: {set(written) - columns}"


def test_stage_signals_is_idempotent_within_a_day(db):
    db.tables["game_snapshots"] = _snapshots(1, 40)
    db.tables["games"] = [{"id": 1, "release_date": (D - timedelta(days=5)).isoformat()}]

    daily.stage_signals(D)
    first = list(db.tables["game_signals"])
    daily.stage_signals(D)

    # Повторный прогон за ту же дату не должен ни удваивать строки,
    # ни менять их содержимое.
    assert db.tables["game_signals"] == first
    assert len(db.tables["game_signals"]) == 1


# ---------------------------------------------------------------------------
# steam: запись порциями
# ---------------------------------------------------------------------------


class FakeSummary:
    def __init__(self, total, positive):
        self.total = total
        self.positive = positive
        self.negative = total - positive

    @property
    def positive_percent(self):
        return round(100 * self.positive / self.total, 2) if self.total else None


def test_flush_steam_writes_games_then_snapshots(db):
    """Порция пишется целиком: сначала games, потом снимки по новым id."""
    db.tables["games"] = [{"id": 7, "steam_appid": 100}]

    details = {
        100: {"steam_appid": 100, "name": "Уже известная"},
        200: {"steam_appid": 200, "name": "Новая"},
    }
    measures = {
        100: {"summary": FakeSummary(150, 140), "followers": None, "price_cents": 999},
        200: {"summary": FakeSummary(20, 20), "followers": 4000, "price_cents": None},
    }
    # У известной игры вчера было 120 отзывов — суточная дельта равна 30.
    written = daily._flush_steam(D, details, measures, yesterday={7: 120})

    assert written == 2
    snaps = {s["game_id"]: s for s in db.written["game_snapshots"]}
    assert snaps[7]["reviews_delta_24h"] == 30
    assert snaps[7]["positive_percent"] == pytest.approx(93.33)
    assert snaps[7]["source"] == "live"
    # У новой игры вчерашнего замера нет — дельта не выдумывается.
    new_id = next(k for k in snaps if k != 7)
    assert snaps[new_id]["reviews_delta_24h"] is None
    assert snaps[new_id]["followers"] == 4000


def test_flush_steam_on_empty_batch_does_nothing(db):
    assert daily._flush_steam(D, {}, {}, yesterday={}) == 0
    assert "game_snapshots" not in db.written


# ---------------------------------------------------------------------------
# classify
# ---------------------------------------------------------------------------


class StubClassifier:
    """Возвращает заранее заданный ответ и считает вызовы."""

    calls: ClassVar[list[tuple[str, str]]] = []

    def __init__(self, llm=None):
        StubClassifier.calls = []

    def classify_game(self, *, name, description, tags):
        StubClassifier.calls.append(("game", name))
        return {
            "mechanics": [
                {"slug": "merge", "confidence": 0.9},
                {"slug": "нет-такого", "confidence": 0.9},
            ],
            "themes": [{"slug": "cozy", "confidence": 0.6}],
            "visual_style": "unknown",
            "session_shape": "unknown",
            "taxonomy_gap": "не хватает записи про уход за растениями",
        }

    def classify_post(self, *, title, body, subreddit):
        StubClassifier.calls.append(("post", title))
        return {
            "mechanics": [{"slug": "cozy-sim", "confidence": 0.8}],
            "themes": [],
            "visual_style": "unknown",
            "session_shape": "unknown",
            "taxonomy_gap": "",
        }


def test_stage_classify_marks_games_once_and_replaces_alias_tags(db, monkeypatch):
    monkeypatch.setattr(daily, "Classifier", StubClassifier)
    monkeypatch.setattr(
        daily,
        "taxonomy_index",
        lambda: {"merge": 10, "cozy": 20, "cozy-sim": 30},
    )

    db.tables["games"] = [
        {"id": 1, "name": "Уже размеченная", "short_desc": "", "steam_tags": []},
        {"id": 2, "name": "Новая игра", "short_desc": "про слияние", "steam_tags": ["Merge"]},
    ]
    db.tables["game_taxonomy"] = [{"game_id": 1, "taxonomy_id": 10, "confidence": 0.9}]
    db.tables["game_signals"] = []
    # Пост со спросом уже размечен по алиасам — и это НЕ должно мешать
    # классификатору его посмотреть.
    db.tables["reddit_posts"] = [
        _post(5, 1, "i wish there was a game about tending plants", demand=True)
    ]
    db.tables["reddit_post_taxonomy"] = [
        {"post_id": 5, "taxonomy_id": 10, "confidence": 0.5, "source": "alias"}
    ]

    stats = daily.stage_classify(D)

    assert stats["games"] == 1
    assert stats["posts"] == 1
    assert [kind for kind, _ in StubClassifier.calls] == ["game", "post"]
    # Уже размеченную игру второй раз не классифицируем — это прямая экономия.
    assert ("game", "Уже размеченная") not in StubClassifier.calls

    game_links = db.written["game_taxonomy"]
    # Slug вне справочника отбрасывается молча: справочник закрытый.
    assert {link["taxonomy_id"] for link in game_links} == {10, 20}
    assert next(link for link in game_links if link["taxonomy_id"] == 10)["is_primary"]

    # Разметка модели заменила алиасную, а не легла рядом с ней.
    final = db.tables["reddit_post_taxonomy"]
    assert {(r["post_id"], r["taxonomy_id"]) for r in final} == {(5, 30)}
    assert stats["gaps"] == ["не хватает записи про уход за растениями"]


# ---------------------------------------------------------------------------
# competition
# ---------------------------------------------------------------------------


def test_stage_competition_marks_crowded_niche(db):
    db.tables["taxonomy"] = [
        {"id": 10, "slug": "merge", "kind": "mechanic", "active": True},
        {"id": 11, "slug": "fishing", "kind": "mechanic", "active": True},
        {"id": 12, "slug": "cozy", "kind": "theme", "active": True},
    ]
    crowded_games = [
        {"id": 100 + i, "release_date": (D - timedelta(days=i + 1)).isoformat()}
        for i in range(30)
    ]
    rare_games = [{"id": 200, "release_date": (D - timedelta(days=20)).isoformat()}]
    db.tables["games"] = crowded_games + rare_games
    db.tables["game_taxonomy"] = [
        {"game_id": g["id"], "taxonomy_id": 10} for g in crowded_games
    ] + [{"game_id": 200, "taxonomy_id": 11}]
    db.tables["game_snapshots"] = [
        {"game_id": g["id"], "date": D.isoformat(), "reviews_total": 500}
        for g in crowded_games
    ] + [{"game_id": 200, "date": D.isoformat(), "reviews_total": 30}]

    daily.stage_competition(D)

    rows = {r["taxonomy_id"]: r for r in db.written["competition_snapshots"]}
    # Темы в контур конкуренции не идут: насыщение — про предложение игр
    # с этой механикой, а не про настроение.
    assert set(rows) == {10, 11}
    assert rows[10]["saturation"] > rows[11]["saturation"]
    assert rows[10]["releases_90d"] == 30


# ---------------------------------------------------------------------------
# mechanic_scores
# ---------------------------------------------------------------------------


def _post(post_id, days_ago, title, demand=False):
    return {
        "id": post_id,
        "post_id": f"t3_{post_id}",
        "subreddit": "gamingsuggestions",
        "title": title,
        "body": "",
        "created_at_utc": (D - timedelta(days=days_ago)).isoformat() + "T10:00:00+00:00",
        "is_demand": demand,
    }


def _links(posts, taxonomy_id):
    return [
        {"post_id": p["id"], "taxonomy_id": taxonomy_id, "confidence": 0.5,
         "source": "alias"}
        for p in posts
    ]


def test_match_new_posts_stores_links_once(db):
    """Разметка по алиасам сохраняется при сборе, а не считается каждый день."""
    db.tables["taxonomy"] = [
        {"id": 10, "slug": "bullet-heaven", "kind": "mechanic", "active": True,
         "label": "Bullet heaven / Survivor-like", "aliases": ["auto shooter"]},
        {"id": 11, "slug": "fishing", "kind": "mechanic", "active": True,
         "label": "Fishing", "aliases": ["fishing game"]},
        {"id": 12, "slug": "merge", "kind": "mechanic", "active": False,
         "label": "Merge", "aliases": ["merge game"]},
    ]
    db.tables["reddit_posts"] = [
        _post(1, 0, "found a great auto shooter"),
        _post(2, 0, "just a screenshot"),
        _post(3, 0, "my merge game devlog"),
    ]

    written = daily._match_new_posts(["t3_1", "t3_2", "t3_3"])

    links = db.written["reddit_post_taxonomy"]
    assert written == 1
    assert links == [
        {"post_id": 1, "taxonomy_id": 10, "confidence": 0.5, "source": "alias"}
    ]
    # Выключенная запись справочника в разметку не идёт.
    assert all(link["taxonomy_id"] != 12 for link in links)


def test_stage_mechanic_scores_combines_steam_and_reddit(db):
    db.tables["taxonomy"] = [
        {
            "id": 10,
            "slug": "bullet-heaven",
            "kind": "mechanic",
            "active": True,
            "label": "Bullet heaven / Survivor-like",
            "aliases": ["auto shooter"],
        },
        {
            "id": 11,
            "slug": "fishing",
            "kind": "mechanic",
            "active": True,
            "label": "Fishing",
            "aliases": ["fishing game"],
        },
    ]
    db.tables["games"] = [{"id": 1}, {"id": 2}]
    db.tables["game_taxonomy"] = [
        {"game_id": 1, "taxonomy_id": 10},
        {"game_id": 2, "taxonomy_id": 11},
    ]
    db.tables["game_signals"] = [
        {"game_id": 1, "date": D.isoformat(), "velocity_7d": 120},
        {"game_id": 2, "date": D.isoformat(), "velocity_7d": 2},
    ]
    db.tables["competition_snapshots"] = [
        {"taxonomy_id": 10, "date": D.isoformat(), "saturation": 0.2},
        {"taxonomy_id": 11, "date": D.isoformat(), "saturation": 0.9},
    ]
    fresh = [_post(i, 1, "great auto shooter run today") for i in range(1, 25)]
    older = [_post(100 + i, 9, "auto shooter thoughts") for i in range(6)]
    fishing = [_post(200 + i, 2, "my fishing game is stuck") for i in range(3)]
    db.tables["reddit_posts"] = fresh + older + fishing
    db.tables["reddit_post_taxonomy"] = (
        _links(fresh, 10) + _links(older, 10) + _links(fishing, 11)
    )
    db.tables["mechanic_snapshots"] = []

    stats = daily.stage_mechanic_scores(D)

    rows = {r["taxonomy_id"]: r for r in db.written["mechanic_snapshots"]}
    assert stats["mechanics"] == 2
    assert rows[10]["reddit_mentions"] == 24
    assert rows[10]["steam_games_n"] == 1
    assert rows[10]["trend_score"] > rows[11]["trend_score"]
    # Ниша свободнее — competition_score выше (это headroom, а не насыщение).
    assert rows[10]["competition_score"] == pytest.approx(0.8)
    assert rows[10]["is_significant"] is True
    assert rows[11]["is_significant"] is False
    # Истории нет — статус «new», выдуманного роста не появляется.
    assert rows[10]["status"] == "new"


def test_stage_chief_analyst_scores_ranks_and_keeps_evidence(db, monkeypatch):
    _radar_fixture(db)

    class StubAnalyst:
        def __init__(self, llm=None):
            pass

        def decide(self, **kwargs):
            self.seen = kwargs
            return {
                "opportunities": [
                    {
                        "title": "Автоматизация в уютной обёртке",
                        "taxonomy_slug": "merge",
                        "decision": "prototype",
                        "reasoning": "растёт и ниша свободна",
                        "risk": "может оказаться сезонным всплеском",
                        "source_game_names": ["Tiny Merge Farm"],
                    },
                    {
                        "title": "Механика вне справочника",
                        "taxonomy_slug": "no-such-slug",
                        "decision": "watch",
                        "reasoning": "…",
                        "risk": "…",
                    },
                ],
                "watchlist": ["fishing"],
                "rejected_note": "остальное не прошло порог объёма",
            }

    monkeypatch.setattr(daily, "ChiefAnalyst", StubAnalyst)

    stats = daily.stage_chief_analyst(D)

    assert stats["opportunities"] == 1
    # Slug вне закрытого справочника отбрасывается, а не создаёт новую сущность.
    assert any("вне справочника" in s for s in stats["skipped"])
    row = db.written["opportunities"][0]
    assert row["rank"] == 1
    assert row["date"] == D.isoformat()
    # Балл считает код, а не модель.
    assert 0 < row["opportunity_score"] <= 100
    assert row["suggested_decision"] in ("watch", "research", "prototype")
    # Компоненты хранятся в той же шкале 0..100, что и итог.
    assert row["competition_score"] == pytest.approx(70.0)
    # Evidence должен позволять через месяц восстановить, откуда вывод.
    assert row["evidence"]["games"][0]["steam_appid"] == 555
    assert row["evidence"]["reddit"][0]["permalink"].startswith("https://")
    assert row["evidence"]["model_decision"] == "prototype"


def test_stage_chief_analyst_caps_prototype_when_slot_is_spent(db, monkeypatch):
    _radar_fixture(db)
    db.tables["decisions"] = [
        {
            "id": 1,
            "opportunity_id": 99,
            "decision": "prototype",
            "decided_at": (D - timedelta(days=2)).isoformat(),
        }
    ]

    class StubAnalyst:
        def __init__(self, llm=None):
            pass

        def decide(self, **kwargs):
            return {
                "opportunities": [
                    {
                        "title": "Что угодно",
                        "taxonomy_slug": "merge",
                        "decision": "prototype",
                        "reasoning": "…",
                        "risk": "…",
                    }
                ],
                "watchlist": [],
                "rejected_note": "",
            }

    monkeypatch.setattr(daily, "ChiefAnalyst", StubAnalyst)

    stats = daily.stage_chief_analyst(D)

    assert stats["prototype_slots_left"] == 0
    # Недельный лимит выбран — сильнее RESEARCH сегодня выдать нельзя.
    assert db.written["opportunities"][0]["suggested_decision"] == "research"


def test_stage_chief_analyst_quiet_day_writes_nothing(db, monkeypatch):
    _radar_fixture(db)
    for row in db.tables["mechanic_snapshots"]:
        row["is_significant"] = False

    monkeypatch.setattr(
        daily, "ChiefAnalyst", lambda llm=None: pytest.fail("модель не должна вызываться")
    )

    stats = daily.stage_chief_analyst(D)

    assert stats["opportunities"] == 0
    assert "opportunities" not in db.written


def _radar_fixture(db):
    """Полный набор данных одного дня: механика, игра, отчёт, спрос."""
    db.tables["taxonomy"] = [
        {"id": 10, "slug": "merge", "label": "Merge", "kind": "mechanic",
         "build_prior": 9, "aliases": ["merge game"], "active": True},
    ]
    db.tables["mechanic_snapshots"] = [
        {
            "taxonomy_id": 10,
            "date": D.isoformat(),
            "trend_score": 82.0,
            "status": "rising",
            "steam_score": 0.9,
            "reddit_score": 0.8,
            "competition_score": 0.7,
            "steam_games_n": 3,
            "reddit_mentions": 40,
            "reddit_demand_n": 12,
            "is_significant": True,
            "notes": "",
        }
    ]
    db.tables["games"] = [
        {
            "id": 1,
            "steam_appid": 555,
            "name": "Tiny Merge Farm",
            "url": "https://store.steampowered.com/app/555/",
            "steam_tags": ["Merge", "Cozy"],
            "release_date": (D - timedelta(days=10)).isoformat(),
            "short_desc": "",
            "price_cents": 499,
        }
    ]
    db.tables["game_taxonomy"] = [{"game_id": 1, "taxonomy_id": 10}]
    db.tables["game_signals"] = [
        {
            "game_id": 1,
            "date": D.isoformat(),
            "velocity_7d": 120,
            "velocity_pct": 0.99,
            "days_since_release": 10,
            "is_anomaly": True,
            "anomaly_reason": "1200 отзывов, velocity_7d=120/день",
        }
    ]
    db.tables["game_snapshots"] = [
        {"game_id": 1, "date": D.isoformat(), "reviews_total": 1200,
         "positive_percent": 93}
    ]
    db.tables["clone_reports"] = [
        {
            "id": 7,
            "game_id": 1,
            "date": D.isoformat(),
            "buildability": 9,
            "differentiation": 0.8,
            "disqualified": False,
            "core_loop": "собрать → слить → улучшить",
            "abstract_pattern": "collect → merge → automate",
            "concepts": [],
            "prototype_days_min": 2,
            "prototype_days_max": 4,
        }
    ]
    db.tables["review_insights"] = [
        {"game_id": 1, "date": D.isoformat(), "unmet_need_strength": 0.7,
         "requested_features": ["больше уровней"]}
    ]
    posts = [
        {
            "id": 900 + i,
            "title": f"looking for a merge game #{i}",
            "subreddit": "gamingsuggestions",
            "permalink": f"https://reddit.com/r/gamingsuggestions/{i}",
            "demand_phrase": "looking for a game like",
            "created_at_utc": (D - timedelta(days=1)).isoformat() + "T10:00:00+00:00",
            "is_demand": True,
        }
        for i in range(3)
    ]
    db.tables["reddit_posts"] = posts
    db.tables["reddit_post_taxonomy"] = [
        {"post_id": p["id"], "taxonomy_id": 10, "confidence": 0.5, "source": "alias"}
        for p in posts
    ]
    db.tables["decisions"] = []
    db.tables["opportunities"] = []


# ---------------------------------------------------------------------------
# predictions
# ---------------------------------------------------------------------------


def test_stage_predictions_fixes_external_observable(db):
    _radar_fixture(db)
    db.tables["competition_snapshots"] = [
        {"taxonomy_id": 10, "date": D.isoformat(), "releases_90d": 30}
    ]
    db.tables["predictions"] = []

    stats = daily.stage_predictions(D)

    made = db.written["predictions"]
    assert stats["made"] == 2
    horizons = {row["horizon_days"]: row for row in made}
    assert set(horizons) == {7, 30}
    for row in made:
        # Прогноз обязан фиксировать ВНЕШНЕЕ событие, а не собственный балл.
        assert row["observable"]["metric"] in (
            "reddit_demand_posts",
            "new_games_with_1000_reviews",
        )
        assert row["observable"]["op"] == ">="
        assert row["resolve_on"] > row["made_on"]
    # 12 постов со спросом сейчас — порог обязан быть заметно выше.
    assert horizons[7]["observable"]["value"] >= 14


def test_stage_predictions_resolves_by_facts_not_by_own_score(db):
    _radar_fixture(db)
    db.tables["competition_snapshots"] = []
    db.tables["predictions"] = [
        {
            "id": 1,
            "taxonomy_id": 10,
            "made_on": (D - timedelta(days=7)).isoformat(),
            "horizon_days": 7,
            "resolve_on": D.isoformat(),
            "observable": {"metric": "reddit_demand_posts", "op": ">=", "value": 2},
            "outcome": "pending",
        },
        {
            "id": 2,
            "taxonomy_id": 10,
            "made_on": (D - timedelta(days=30)).isoformat(),
            "horizon_days": 30,
            "resolve_on": D.isoformat(),
            "observable": {
                "metric": "new_games_with_1000_reviews",
                "op": ">=",
                "value": 5,
                "reviews_threshold": 1000,
            },
            "outcome": "pending",
        },
    ]

    stats = daily.stage_predictions(D)

    assert stats["resolved"] == 2
    resolved = {r["id"]: r for r in db.tables["predictions"] if "outcome" in r}
    # Три поста со спросом за неделю — прогноз «не меньше двух» подтвердился.
    assert resolved[1]["outcome"] == "correct"
    assert resolved[1]["observed_value"]["value"] == 3
    # Одна игра с 1200 отзывов против обещанных пяти — не подтвердился.
    assert resolved[2]["outcome"] == "wrong"


def test_stage_mechanic_scores_uses_history_for_status(db):
    db.tables["taxonomy"] = [
        {"id": 10, "slug": "merge", "kind": "mechanic", "active": True,
         "label": "Merge", "aliases": ["merge game"]},
    ]
    db.tables["games"] = [{"id": 1}]
    db.tables["game_taxonomy"] = [{"game_id": 1, "taxonomy_id": 10}]
    db.tables["game_signals"] = [
        {"game_id": 1, "date": D.isoformat(), "velocity_7d": 50}
    ]
    posts = [_post(i, 1, "looking for a merge game") for i in range(1, 30)]
    db.tables["reddit_posts"] = posts
    db.tables["reddit_post_taxonomy"] = _links(posts, 10)
    db.tables["competition_snapshots"] = []
    db.tables["mechanic_snapshots"] = [
        {
            "taxonomy_id": 10,
            "date": (D - timedelta(days=i)).isoformat(),
            "trend_score": 90.0,
        }
        for i in (1, 2, 3)
    ]

    daily.stage_mechanic_scores(D)

    row = next(r for r in db.written["mechanic_snapshots"] if r["taxonomy_id"] == 10)
    # Единственная механика в когорте: перцентиль 0.5, балл 50 — статус
    # считается от собственного пика 90, значит это падение.
    assert row["status"] == "declining"
