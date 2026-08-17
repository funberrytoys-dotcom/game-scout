"""Тесты стадий на поддельной БД.

Стадии, которым не нужны ни сеть, ни модель (signals, competition,
mechanic_scores), проверяются целиком: имена колонок, ключи upsert,
идемпотентность по дате. Без этого «контракт с БД» проверяется только
живым прогоном, а он бывает раз в сутки.
"""

from datetime import date, timedelta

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
                store.append(dict(row))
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
        return len(ids)


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(daily, "select_all", fake.select_all)
    monkeypatch.setattr(daily, "upsert", fake.upsert)
    monkeypatch.setattr(daily, "upsert_returning", fake.upsert_returning)
    monkeypatch.setattr(daily, "insert_rows", fake.insert_rows)
    monkeypatch.setattr(daily, "delete_ids", fake.delete_ids)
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
