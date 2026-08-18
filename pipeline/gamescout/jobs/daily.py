"""Ежедневный прогон.

Порядок стадий важен: сигналы считаются только после сохранения снимков,
Clone Hunter запускается только по аномалиям, Chief Analyst — последним.

Каждая стадия обязана быть идемпотентной по дате: повторный запуск за тот же
день не должен ломать данные и не должен удваивать записи. Все записи идут
через upsert по (сущность, дата).

Стадии тонкие: собрать строки из БД, отдать в чистые функции analysis/,
записать результат. Вся арифметика живёт в analysis/ и покрыта тестами —
здесь её быть не должно, иначе проверить пайплайн можно только на живой базе.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

from ..agents.chief_analyst import ChiefAnalyst
from ..agents.classifier import Classifier, collect_taxonomy_gaps
from ..agents.clone_hunter import CloneHunter
from ..agents.llm import LLM, BudgetExceeded
from ..agents.review_miner import ReviewMiner
from ..analysis import aggregate as agg
from ..analysis import matching
from ..analysis.aggregate import MechanicInput, NicheGame
from ..analysis.scoring import buildability_to_unit
from ..collectors.reddit import RedditClient
from ..collectors.steam import SteamClient
from ..config import load_config
from ..db import (
    chunked,
    client,
    delete_ids,
    finish_run,
    insert_rows,
    insert_run,
    select_all,
    taxonomy_index,
    upsert,
    upsert_returning,
)

log = logging.getLogger(__name__)

# Один бюджет на весь прогон: иначе каждая LLM-стадия получит свои пять
# долларов, и дневной лимит превратится в лимит на стадию.
_LLM: LLM | None = None


def _llm() -> LLM:
    global _LLM
    if _LLM is None:
        _LLM = LLM()
    return _LLM


def _iso(day: date) -> str:
    return day.isoformat()


def _now() -> str:
    return datetime.now(UTC).isoformat()


# ---------------------------------------------------------------------------
# Стадии
# ---------------------------------------------------------------------------


def stage_steam(today: date) -> dict[str, Any]:
    """Собрать Steam: обнаружение, детали, сводки по отзывам, снимки.

    Опрашиваются не только новые релизы: игра остаётся в ежедневном опросе
    `track_days_after_release` дней. Без этого ряд снимков рвётся, а вся
    система построена на дельтах.

    Детали (теги, описание, цена) тянутся не каждый день — они почти не
    меняются, а страница игры это лишний HTTP-запрос к жёстко лимитированному
    хосту. Сводка по отзывам собирается всегда: именно она и есть сигнал.
    """
    cfg = load_config().steam
    disc = cfg.get("discovery", {})
    steam = SteamClient()

    existing = select_all(
        "games",
        "id,steam_appid,name,url,release_date,is_released,price_cents,"
        "developer,publisher,steam_tags,short_desc,header_image,updated_at",
    )
    by_appid = {int(r["steam_appid"]): r for r in existing}

    track_days = int(disc.get("track_days_after_release", 180))
    refresh_days = int(disc.get("details_refresh_days", 14))
    max_per_run = int(disc.get("max_games_per_run", 600))
    exclude = {t.lower() for t in disc.get("exclude_tags", [])}
    min_reviews = int(disc.get("min_reviews_to_track", 10))
    new_releases_days = int(disc.get("new_releases_days", 60))

    discovered = steam.discover(
        unreleased=False, max_games=int(disc.get("max_new_games_per_run", 400))
    )
    upcoming = steam.discover(
        unreleased=True, max_games=int(disc.get("max_upcoming_per_run", 120))
    )

    # Число отслеживаемых игр растёт линейно — за полгода это тысячи, а
    # тридцать запросов в минуту это жёсткий потолок. Поэтому опрос разведён
    # по приоритетам: свежие игры (внутри окна аномалий) — каждый день,
    # остальные — не реже раза в неделю. Если потолок всё-таки упрётся,
    # подождут именно старые, а не те, ради которых всё затевалось.
    hot_days = int(load_config().steam.get("anomaly", {}).get("max_days_since_release", 45))
    hot_days += int(disc.get("hot_window_margin_days", 15))
    cold_refresh = int(disc.get("cold_refresh_days", 7))
    seen_recently = {
        int(r["game_id"])
        for r in select_all(
            "game_snapshots",
            "game_id,date",
            gte={"date": _iso(today - timedelta(days=cold_refresh - 1))},
        )
    }

    hot: list[int] = []
    cold: list[int] = []
    for row in sorted(
        existing,
        key=lambda r: (agg.as_date(r.get("release_date")) or date.min),
        reverse=True,
    ):
        if not _still_tracked(row, today, track_days):
            continue
        appid = int(row["steam_appid"])
        released = agg.as_date(row.get("release_date"))
        is_hot = released is None or (today - released).days <= hot_days
        if is_hot:
            hot.append(appid)
        elif int(row["id"]) not in seen_recently:
            cold.append(appid)

    work = list(dict.fromkeys([*discovered, *upcoming, *hot, *cold]))[:max_per_run]

    # Вчерашние итоги нужны для суточной дельты — берём один раз на прогон.
    yesterday = {
        int(r["game_id"]): r.get("reviews_total")
        for r in select_all(
            "game_snapshots",
            "game_id,reviews_total",
            filters={"date": _iso(today - timedelta(days=1))},
        )
    }

    details: dict[int, dict[str, Any]] = {}
    measures: dict[int, dict[str, Any]] = {}
    written = 0
    skipped = {
        "not_a_game": 0,
        "excluded_tag": 0,
        "too_small": 0,
        "too_old": 0,
        "errors": 0,
    }

    for i, appid in enumerate(work, 1):
        known = by_appid.get(appid)
        try:
            if _needs_details(known, today, refresh_days):
                game = steam.app_details(appid)
                if game is None:
                    skipped["not_a_game"] += 1
                    continue
                # Пользовательские теги обязательны: жанры из appdetails
                # («Indie», «Casual») для поиска механик бесполезны.
                # Тем же запросом забираем раскрытие про генеративный ИИ.
                page = steam.page_details(appid)
                if page.tags:
                    game.tags = page.tags
                if exclude & {t.lower() for t in game.tags}:
                    skipped["excluded_tag"] += 1
                    continue
                # Новую игру берём в отслеживание, только если релиз свежий.
                # Старую игру, случайно попавшую в выдачу, отслеживать поздно:
                # её кривая роста давно в прошлом.
                if (
                    known is None
                    and game.is_released
                    and game.release_date is not None
                    and (today - game.release_date).days > new_releases_days
                ):
                    skipped["too_old"] += 1
                    continue
                details[appid] = {
                    "steam_appid": appid,
                    "name": game.name,
                    "url": game.url,
                    "release_date": _iso(game.release_date) if game.release_date else None,
                    "is_released": game.is_released,
                    "price_cents": game.price_cents,
                    "developer": game.developer,
                    "publisher": game.publisher,
                    "steam_tags": game.tags,
                    "short_desc": game.short_desc,
                    "header_image": game.header_image,
                    "ai_disclosure": page.ai_disclosure,
                    "updated_at": _now(),
                }
                is_released = game.is_released
            else:
                is_released = bool(known.get("is_released", True))

            summary = steam.review_summary(appid)
            # Подписчики — опережающий сигнал, но стоят отдельного запроса,
            # поэтому берём их только там, где отзывов ещё нет физически.
            followers = steam.followers(appid) if not is_released else None
        except Exception:
            log.exception("appid=%s: не удалось собрать", appid)
            skipped["errors"] += 1
            continue

        if known is None and is_released:
            total = summary.total if summary else 0
            if total < min_reviews:
                skipped["too_small"] += 1
                details.pop(appid, None)
                continue

        measures[appid] = {
            "summary": summary,
            "followers": followers,
            "price_cents": (details.get(appid) or known or {}).get("price_cents"),
        }

        # Пишем порциями, а не одним куском в конце. Полный опрос идёт
        # больше часа, и всё это время незаписанные данные висят в памяти:
        # любой обрыв — GitHub Actions по таймауту, убитый процесс — стирал
        # бы час работы целиком.
        if len(measures) >= FLUSH_EVERY:
            written += _flush_steam(today, details, measures, yesterday)
            details, measures = {}, {}
            log.info("steam: обработано %s из %s, записано снимков %s", i, len(work), written)

    written += _flush_steam(today, details, measures, yesterday)

    return {
        "discovered": len(discovered),
        "upcoming": len(upcoming),
        "polled": len(work),
        "snapshots": written,
        "skipped": skipped,
    }


# Через сколько собранных игр сбрасывать порцию в БД.
FLUSH_EVERY = 40


def _flush_steam(
    today: date,
    details: dict[int, dict[str, Any]],
    measures: dict[int, dict[str, Any]],
    yesterday: dict[int, Any],
) -> int:
    """Записать порцию: сначала games, потом снимки по полученным id."""
    if not measures:
        return 0

    upsert("games", list(details.values()), on_conflict="steam_appid")
    ids = {
        int(r["steam_appid"]): int(r["id"])
        for r in select_all(
            "games", "id,steam_appid", filters={"steam_appid": list(measures)}
        )
    }

    snapshots: list[dict[str, Any]] = []
    for appid, m in measures.items():
        game_id = ids.get(appid)
        if game_id is None:
            continue
        summary = m["summary"]
        prev = yesterday.get(game_id)
        delta = (
            max(summary.total - int(prev), 0)
            if summary is not None and prev is not None
            else None
        )
        snapshots.append(
            {
                "game_id": game_id,
                "date": _iso(today),
                "reviews_total": summary.total if summary else None,
                "reviews_positive": summary.positive if summary else None,
                "reviews_negative": summary.negative if summary else None,
                "positive_percent": summary.positive_percent if summary else None,
                "followers": m["followers"],
                "price_cents": m["price_cents"],
                "reviews_delta_24h": delta,
                "source": "live",
            }
        )

    upsert("game_snapshots", snapshots, on_conflict="game_id,date")
    return len(snapshots)


def _still_tracked(row: dict[str, Any], today: date, track_days: int) -> bool:
    """Невышедшие игры отслеживаем всегда, вышедшие — пока свежие."""
    if not row.get("is_released", True):
        return True
    released = agg.as_date(row.get("release_date"))
    if released is None:
        return False
    return 0 <= (today - released).days <= track_days


def _needs_details(row: dict[str, Any] | None, today: date, refresh_days: int) -> bool:
    if row is None or not row.get("steam_tags"):
        return True
    # У невышедшей игры может смениться статус релиза — это событие нельзя
    # пропустить на две недели.
    if not row.get("is_released", True):
        return True
    updated = agg.as_date(row.get("updated_at"))
    return updated is None or (today - updated).days >= refresh_days


def stage_signals(today: date) -> dict[str, Any]:
    """Пересчитать game_signals за сегодня.

    Перцентили считаются по когорте ТЕКУЩЕГО дня: скорость января и скорость
    августа несопоставимы, перцентиль по всей истории — это медленный дрейф,
    а не сигнал.
    """
    cfg = load_config()
    rules = cfg.steam.get("anomaly", {})

    snapshots = select_all(
        "game_snapshots",
        "game_id,date,reviews_total,positive_percent",
        gte={"date": _iso(today - timedelta(days=60))},
        lte={"date": _iso(today)},
    )
    games = select_all("games", "id,release_date,steam_tags")
    release_dates = {int(g["id"]): agg.as_date(g.get("release_date")) for g in games}
    tags = {int(g["id"]): (g.get("steam_tags") or []) for g in games}

    # Сложность паттерна берётся из справочника: теги игры сопоставляются
    # с механиками по алиасам, у каждой механики руками проставлен build_prior.
    taxonomy = [
        r
        for r in select_all("taxonomy", "id,slug,label,aliases,kind,active,build_prior")
        if r.get("active")
    ]
    prior_by_taxonomy = {int(r["id"]): r.get("build_prior") for r in taxonomy}
    matchers = matching.build_matchers(taxonomy)
    build_priors = {
        gid: [
            prior_by_taxonomy.get(t)
            for t in matching.match_text(" ".join(game_tags), matchers)
        ]
        for gid, game_tags in tags.items()
        if game_tags
    }

    rows = agg.game_signal_rows(
        today=today,
        snapshots=snapshots,
        release_dates=release_dates,
        rules=rules,
        tags=tags,
        build_priors=build_priors,
        solo_cfg=cfg.scoring.get("solo", {}),
    )
    upsert("game_signals", rows, on_conflict="game_id,date")

    anomalies = [r for r in rows if r["is_anomaly"]]
    scored = [r for r in rows if r.get("solo_score") is not None]
    top = sorted(scored, key=lambda r: -r["solo_score"])[:5]
    return {
        "games": len(rows),
        "anomalies": len(anomalies),
        "with_tags": sum(1 for t in tags.values() if t),
        "top_solo": [(r["game_id"], r["solo_score"]) for r in top],
    }


def stage_reddit(today: date) -> dict[str, Any]:
    """Собрать посты и разметить demand-фразы.

    Считаем по своей базе, а не запросами к Reddit: поиск релевантностный и
    неполный, два одинаковых запроса в разные дни дают разное число
    результатов — «рост упоминаний» окажется артефактом поиска.
    """
    cfg = load_config().reddit
    collection = cfg.get("collection", {})
    limit = int(collection.get("posts_per_subreddit", 500))
    reddit = RedditClient()

    known = {
        r["post_id"]
        for r in select_all(
            "reddit_posts",
            "post_id",
            gte={"created_at_utc": _iso(today - timedelta(days=60))},
        )
    }

    rows: list[dict[str, Any]] = []
    errors: dict[str, str] = {}
    seen = 0

    for sub in cfg.get("subreddits", []):
        streak_known = 0
        try:
            for post in reddit.iter_new(sub, limit=limit):
                seen += 1
                if post.post_id in known:
                    streak_known += 1
                    # Целая страница уже виденного — дальше только старее.
                    if streak_known >= 100:
                        break
                    continue
                streak_known = 0
                rows.append(
                    {
                        "post_id": post.post_id,
                        "subreddit": post.subreddit,
                        "title": post.title,
                        "body": post.body,
                        "author": post.author,
                        "score": post.score,
                        "num_comments": post.num_comments,
                        "permalink": post.permalink,
                        "created_at_utc": post.created_at.isoformat(),
                        "is_demand": post.is_demand,
                        "demand_phrase": post.demand_phrase,
                    }
                )
        except Exception as exc:
            log.exception("reddit r/%s упал", sub)
            errors[sub] = str(exc)

    upsert("reddit_posts", rows, on_conflict="post_id")
    matched = _match_new_posts([r["post_id"] for r in rows])

    week_ago = _iso(today - timedelta(days=7))
    recent = select_all(
        "reddit_posts", "id,is_demand", gte={"created_at_utc": week_ago}
    )
    return {
        "subreddits": len(cfg.get("subreddits", [])),
        "seen": seen,
        "new": len(rows),
        "new_demand": sum(1 for r in rows if r["is_demand"]),
        "matched_to_taxonomy": matched,
        "posts_7d": len(recent),
        "demand_7d": sum(1 for r in recent if r.get("is_demand")),
        "errors": errors,
    }


def _match_new_posts(post_ids: list[str]) -> int:
    """Разметить свежие посты сопоставлением по алиасам справочника.

    Делается один раз на пост, при сборе. Классификатор потом уточнит те
    посты, где сформулирован спрос, и перепишет связь на свою — она точнее.
    """
    if not post_ids:
        return 0

    taxonomy = [
        r
        for r in select_all("taxonomy", "id,slug,label,aliases,kind,active")
        if r.get("active")
    ]
    matchers = matching.build_matchers(taxonomy)

    stored: list[dict[str, Any]] = []
    for batch in chunked(post_ids, 200):
        stored.extend(
            select_all(
                "reddit_posts", "id,title,body", filters={"post_id": list(batch)}
            )
        )

    links = [
        {
            "post_id": int(post["id"]),
            "taxonomy_id": taxonomy_id,
            # Совпадение по алиасу — это не «уверенность модели», а факт
            # присутствия термина. 0.5 честнее любой красивой цифры.
            "confidence": 0.5,
            "source": "alias",
        }
        for post in stored
        for taxonomy_id in matching.match_text(
            f"{post.get('title') or ''}\n{post.get('body') or ''}", matchers
        )
    ]
    upsert("reddit_post_taxonomy", links, on_conflict="post_id,taxonomy_id")
    return len(links)


def stage_classify(today: date) -> dict[str, Any]:
    """Классифицировать новые игры и посты со спросом в закрытую таксономию.

    Игра классифицируется ОДИН раз, а не каждый день: механика игры не
    меняется, а справочник целиком уходит в системный промпт, поэтому вызов
    стоит дороже, чем кажется по размеру входа.

    Через модель идут только посты с формулировкой спроса — там важно понять,
    чего человек ХОЧЕТ. Упоминания по всем остальным постам считаются
    сопоставлением по алиасам (analysis/matching.py): гнать тысячи постов
    через модель дороже дневного бюджета целиком.
    """
    limits = load_config().limits
    slug_to_id = taxonomy_index()
    classifier = Classifier(llm=_llm())

    stats: dict[str, Any] = {"games": 0, "posts": 0, "gaps": [], "partial": False}
    gaps: list[dict[str, Any]] = []

    # --- игры -------------------------------------------------------------
    classified = {int(r["game_id"]) for r in select_all("game_taxonomy", "game_id")}
    velocity = {
        int(r["game_id"]): agg.as_float(r.get("velocity_7d")) or 0.0
        for r in select_all(
            "game_signals", "game_id,velocity_7d", filters={"date": _iso(today)}
        )
    }
    games = [
        g
        for g in select_all("games", "id,name,short_desc,steam_tags")
        if int(g["id"]) not in classified
    ]
    # Сначала те, что растут прямо сейчас: если упрёмся в потолок, потолок
    # срежет неинтересное, а не наоборот.
    games.sort(key=lambda g: velocity.get(int(g["id"]), 0.0), reverse=True)
    games = games[: int(limits.get("classify_games_per_run", 150))]

    links: list[dict[str, Any]] = []
    for game in games:
        try:
            result = classifier.classify_game(
                name=game["name"],
                description=game.get("short_desc") or "",
                tags=game.get("steam_tags") or [],
            )
        except BudgetExceeded:
            log.warning("бюджет LLM исчерпан на классификации игр")
            stats["partial"] = "бюджет исчерпан на классификации игр"
            break
        except Exception:
            log.exception("классификация игры id=%s упала", game["id"])
            continue

        gaps.append(result)
        links.extend(_taxonomy_links(result, slug_to_id, "game_id", int(game["id"])))
        stats["games"] += 1

    upsert("game_taxonomy", links, on_conflict="game_id,taxonomy_id")

    # --- посты со спросом --------------------------------------------------
    candidates = select_all(
        "reddit_posts",
        "id,title,body,subreddit,created_at_utc",
        filters={"is_demand": True},
        gte={"created_at_utc": _iso(today - timedelta(days=30))},
        order="created_at_utc",
        desc=True,
    )
    # Разметка по алиасам есть почти у каждого поста, поэтому «уже размечен»
    # надо считать только по строкам от модели — иначе классификатор не
    # получит ни одного поста и контур спроса будет тихо пустым.
    done: set[int] = set()
    if candidates:
        done = {
            int(r["post_id"])
            for r in select_all(
                "reddit_post_taxonomy",
                "post_id,source",
                filters={"source": "llm"},
                gte={"post_id": min(int(p["id"]) for p in candidates)},
            )
        }
    posts = [p for p in candidates if int(p["id"]) not in done][
        : int(limits.get("classify_demand_posts_per_run", 80))
    ]

    post_links: list[dict[str, Any]] = []
    classified_posts: list[int] = []
    if not stats["partial"]:
        for post in posts:
            try:
                result = classifier.classify_post(
                    title=post["title"],
                    body=post.get("body") or "",
                    subreddit=post["subreddit"],
                )
            except BudgetExceeded:
                log.warning("бюджет LLM исчерпан на классификации постов")
                stats["partial"] = "бюджет исчерпан на классификации постов"
                break
            except Exception:
                log.exception("классификация поста id=%s упала", post["id"])
                continue

            gaps.append(result)
            post_links.extend(
                _taxonomy_links(
                    result, slug_to_id, "post_id", int(post["id"]), with_primary=False
                )
            )
            classified_posts.append(int(post["id"]))
            stats["posts"] += 1

    # У постов со спросом разметка модели ЗАМЕНЯЕТ алиасную, а не дополняет.
    # «Надоели рогалики, хочу что-то спокойное про растения» по алиасам даёт
    # roguelite — то есть ровно то, чего человек НЕ хочет. В подсчёте
    # упоминаний это терпимо, в компоненте спроса — нет.
    if classified_posts:
        client().table("reddit_post_taxonomy").delete().in_(
            "post_id", classified_posts
        ).eq("source", "alias").execute()
    upsert("reddit_post_taxonomy", post_links, on_conflict="post_id,taxonomy_id")

    # Кандидаты в справочник — только в лог прогона. Автоматически в YAML
    # они не попадают: закрытость таксономии в этом и состоит.
    stats["gaps"] = collect_taxonomy_gaps(gaps)[:40]
    return stats


def _taxonomy_links(
    result: dict[str, Any],
    slug_to_id: dict[str, int],
    key: str,
    entity_id: int,
    *,
    with_primary: bool = True,
) -> list[dict[str, Any]]:
    """Ответ классификатора -> строки связи с таксономией.

    Slug, которого нет в справочнике, молча отбрасывается: справочник
    закрытый, и придуманная моделью запись не должна просочиться окольным
    путём.
    """
    rows: list[dict[str, Any]] = []
    seen: set[int] = set()

    mechanics = sorted(
        [m for m in result.get("mechanics", []) if m.get("slug") in slug_to_id],
        key=lambda m: float(m.get("confidence") or 0),
        reverse=True,
    )
    for i, item in enumerate(mechanics):
        taxonomy_id = slug_to_id[item["slug"]]
        if taxonomy_id in seen:
            continue
        seen.add(taxonomy_id)
        rows.append(
            {
                key: entity_id,
                "taxonomy_id": taxonomy_id,
                "confidence": round(float(item.get("confidence") or 0.5), 2),
                **({"is_primary": i == 0} if with_primary else {}),
            }
        )

    for item in result.get("themes", []):
        taxonomy_id = slug_to_id.get(item.get("slug", ""))
        if taxonomy_id is None or taxonomy_id in seen:
            continue
        seen.add(taxonomy_id)
        rows.append(
            {
                key: entity_id,
                "taxonomy_id": taxonomy_id,
                "confidence": round(float(item.get("confidence") or 0.5), 2),
            }
        )

    # Стиль и формат сессии модель отдаёт одним slug без уверенности —
    # ставим фиксированную 0.75, чтобы не выдумывать точность, которой нет.
    for field_name in ("visual_style", "session_shape"):
        taxonomy_id = slug_to_id.get(str(result.get(field_name) or ""))
        if taxonomy_id is None or taxonomy_id in seen:
            continue
        seen.add(taxonomy_id)
        rows.append({key: entity_id, "taxonomy_id": taxonomy_id, "confidence": 0.75})

    return rows


def stage_competition(today: date) -> dict[str, Any]:
    """Посчитать насыщение ниш из уже собранных Steam-данных.

    Считается по отслеживаемой выборке, а не по всему магазину: полного
    каталога у нас нет и не будет. Для сравнения ниш между собой этого
    достаточно — важно отношение, а не абсолют.
    """
    releases_ceiling = int(
        load_config().scoring.get("competition", {}).get("releases_ceiling", 60)
    )
    mechanics = {
        int(r["id"])
        for r in select_all("taxonomy", "id,kind,active")
        if r["kind"] == "mechanic" and r["active"]
    }
    release_dates = {
        int(g["id"]): agg.as_date(g.get("release_date"))
        for g in select_all("games", "id,release_date")
    }
    reviews = _latest_reviews(today)

    games_by_mechanic: dict[int, list[NicheGame]] = defaultdict(list)
    for link in select_all("game_taxonomy", "game_id,taxonomy_id"):
        taxonomy_id = int(link["taxonomy_id"])
        if taxonomy_id not in mechanics:
            continue
        game_id = int(link["game_id"])
        games_by_mechanic[taxonomy_id].append(
            NicheGame(
                release_date=release_dates.get(game_id),
                reviews_total=reviews.get(game_id),
            )
        )

    rows = agg.competition_rows(
        today=today,
        games_by_mechanic={m: games_by_mechanic.get(m, []) for m in mechanics},
        releases_ceiling=releases_ceiling,
    )
    upsert("competition_snapshots", rows, on_conflict="taxonomy_id,date")

    crowded = sorted(rows, key=lambda r: -(r["saturation"] or 0))[:5]
    return {
        "mechanics": len(rows),
        "most_crowded": [
            {"taxonomy_id": r["taxonomy_id"], "saturation": r["saturation"]}
            for r in crowded
        ],
    }


def _latest_reviews(today: date) -> dict[int, int]:
    """Последнее известное число отзывов по каждой игре.

    Смотрим окно в 30 дней: всё, что нужно контуру конкуренции, есть в
    активном отслеживании, а тянуть год снимков ради одного числа — это
    сотни тысяч строк на ровном месте.
    """
    latest: dict[int, tuple[date, int]] = {}
    for row in select_all(
        "game_snapshots",
        "game_id,date,reviews_total",
        gte={"date": _iso(today - timedelta(days=30))},
    ):
        day = agg.as_date(row.get("date"))
        total = row.get("reviews_total")
        if day is None or total is None:
            continue
        game_id = int(row["game_id"])
        if game_id not in latest or latest[game_id][0] < day:
            latest[game_id] = (day, int(total))
    return {gid: value for gid, (_, value) in latest.items()}


def stage_mechanic_scores(today: date) -> dict[str, Any]:
    """Свести всё в mechanic_snapshots: компоненты, TrendScore, статусы."""
    cfg = load_config()
    scoring_cfg = cfg.scoring

    taxonomy = select_all("taxonomy", "id,slug,kind,label,aliases,active")
    mechanics = [r for r in taxonomy if r["kind"] == "mechanic" and r["active"]]
    mech_ids = {int(r["id"]) for r in mechanics}

    velocity = {
        int(r["game_id"]): agg.as_float(r.get("velocity_7d"))
        for r in select_all(
            "game_signals", "game_id,velocity_7d", filters={"date": _iso(today)}
        )
    }
    games_by_mechanic: dict[int, list[float]] = defaultdict(list)
    for link in select_all("game_taxonomy", "game_id,taxonomy_id"):
        taxonomy_id = int(link["taxonomy_id"])
        value = velocity.get(int(link["game_id"]))
        if taxonomy_id in mech_ids and value is not None:
            games_by_mechanic[taxonomy_id].append(value)

    # Тексты постов здесь не нужны: разметка уже сохранена при сборе.
    posts = select_all(
        "reddit_posts",
        "id,created_at_utc,is_demand",
        gte={"created_at_utc": _iso(today - timedelta(days=31))},
    )
    windows = agg.mention_windows(
        today=today, posts=posts, tags=_taxonomy_tags(posts, mech_ids)
    )

    saturation = {
        int(r["taxonomy_id"]): agg.as_float(r.get("saturation"))
        for r in select_all(
            "competition_snapshots",
            "taxonomy_id,saturation",
            filters={"date": _iso(today)},
        )
    }

    history: dict[int, list[float]] = defaultdict(list)
    past = select_all(
        "mechanic_snapshots",
        "taxonomy_id,date,trend_score",
        gte={"date": _iso(today - timedelta(days=21))},
        lte={"date": _iso(today - timedelta(days=1))},
        order="date",
    )
    for row in past:
        value = agg.as_float(row.get("trend_score"))
        if value is not None:
            history[int(row["taxonomy_id"])].append(value)

    items = [
        MechanicInput(
            taxonomy_id=int(m["id"]),
            slug=str(m["slug"]),
            games_n=len(games_by_mechanic.get(int(m["id"]), [])),
            mean_velocity=(
                sum(games_by_mechanic[int(m["id"])]) / len(games_by_mechanic[int(m["id"])])
                if games_by_mechanic.get(int(m["id"]))
                else None
            ),
            mentions=windows.get(int(m["id"]), agg.MentionWindow()),
            saturation=saturation.get(int(m["id"])),
            history=tuple(history.get(int(m["id"]), [])),
        )
        for m in mechanics
    ]

    rows = agg.mechanic_score_rows(today=today, items=items, scoring_cfg=scoring_cfg)
    upsert("mechanic_snapshots", rows, on_conflict="taxonomy_id,date")

    significant = [r for r in rows if r["is_significant"]]
    top = sorted(
        significant, key=lambda r: -(r["trend_score"] or 0)
    )[:10]
    slug_by_id = {int(m["id"]): m["slug"] for m in mechanics}
    return {
        "mechanics": len(rows),
        "significant": len(significant),
        "top": [
            {
                "slug": slug_by_id.get(r["taxonomy_id"]),
                "score": r["trend_score"],
                "status": r["status"],
            }
            for r in top
        ],
    }


def _taxonomy_tags(
    posts: Sequence[dict[str, Any]], keep: set[int] | None = None
) -> dict[Any, set[int]]:
    """post.id -> механики поста, по сохранённой разметке.

    Внутренние id растут монотонно, поэтому минимальный id окна работает как
    дешёвая граница выборки: без неё пришлось бы каждый день читать всю
    таблицу связей, а она растёт бесконечно.
    """
    if not posts:
        return {}
    min_id = min(int(p["id"]) for p in posts)
    tags: dict[Any, set[int]] = defaultdict(set)
    for link in select_all(
        "reddit_post_taxonomy", "post_id,taxonomy_id", gte={"post_id": min_id}
    ):
        taxonomy_id = int(link["taxonomy_id"])
        if keep is None or taxonomy_id in keep:
            tags[int(link["post_id"])].add(taxonomy_id)
    return tags


def stage_review_mining(today: date) -> dict[str, Any]:
    """Разобрать отзывы у топ-N быстрорастущих игр.

    Ценность не в оценке «нравится / не нравится» — она и так известна из
    магазина, а в жалобах и просьбах: это готовое ТЗ на дифференциацию.
    """
    limits = load_config().limits
    top_n = int(limits.get("review_mining_top_n", 25))
    per_game = int(limits.get("reviews_per_game", 200))

    targets = _top_anomalies(today, top_n)
    if not targets:
        return {"games": 0, "note": "аномалий за сегодня нет"}

    done = {
        int(r["game_id"])
        for r in select_all("review_insights", "game_id", filters={"date": _iso(today)})
    }
    games = {int(g["id"]): g for g in select_all("games", "id,steam_appid,name")}

    steam = SteamClient()
    miner = ReviewMiner(llm=_llm())
    stats: dict[str, Any] = {"games": 0, "reviews": 0, "partial": False}

    for row in targets:
        game_id = int(row["game_id"])
        game = games.get(game_id)
        if game is None or game_id in done:
            continue

        try:
            reviews = list(
                steam.iter_reviews(int(game["steam_appid"]), max_reviews=per_game)
            )
        except Exception:
            log.exception("не удалось скачать отзывы appid=%s", game["steam_appid"])
            continue

        upsert(
            "game_reviews",
            [
                {
                    "game_id": game_id,
                    "steam_review_id": r.review_id,
                    "language": r.language,
                    "body": r.body,
                    "voted_up": r.voted_up,
                    "votes_helpful": r.votes_helpful,
                    "playtime_minutes": r.playtime_minutes,
                    "created_at_steam": r.created_at.isoformat(),
                }
                for r in reviews
            ],
            on_conflict="game_id,steam_review_id",
        )
        stats["reviews"] += len(reviews)

        try:
            insight = miner.mine(
                game_name=game["name"], reviews=[r.body for r in reviews]
            )
        except BudgetExceeded:
            log.warning("бюджет LLM исчерпан на разборе отзывов")
            stats["partial"] = "бюджет исчерпан на разборе отзывов"
            break
        except Exception:
            log.exception("разбор отзывов упал, game_id=%s", game_id)
            continue

        upsert(
            "review_insights",
            [
                {
                    "game_id": game_id,
                    "date": _iso(today),
                    "reviews_analyzed": len(reviews),
                    "likes": insight.get("likes", []),
                    "complaints": insight.get("complaints", []),
                    "requested_features": insight.get("requested_features", []),
                    "retention_problems": insight.get("retention_problems", []),
                    "interesting_mechanics": insight.get("interesting_mechanics", []),
                    "language_patterns": insight.get("language_patterns", []),
                    "unmet_need_strength": insight.get("unmet_need_strength"),
                    "model": _llm().analyst_model,
                }
            ],
            on_conflict="game_id,date",
        )
        stats["games"] += 1

    return stats


def _top_anomalies(today: date, top_n: int) -> list[dict[str, Any]]:
    return select_all(
        "game_signals",
        "game_id,velocity_7d,velocity_pct,acceleration,days_since_release,anomaly_reason",
        filters={"date": _iso(today), "is_anomaly": True},
        order="velocity_pct",
        desc=True,
        limit=top_n,
    )


def stage_clone_hunter(today: date) -> dict[str, Any]:
    """Прогнать Clone Hunter по TOP-N аномалиям.

    Только по аномалиям: на всех играх это деньги, выброшенные на игры,
    которые системе неинтересны. Результат разбора отзывов передаётся внутрь —
    жалобы и просьбы игроков и есть материал для дифференциации.
    """
    limits = load_config().limits
    top_n = int(limits.get("clone_hunter_top_n", 15))

    targets = _top_anomalies(today, top_n)
    if not targets:
        return {"reports": 0, "note": "аномалий за сегодня нет"}

    games = {
        int(g["id"]): g
        for g in select_all(
            "games", "id,steam_appid,name,short_desc,steam_tags,price_cents"
        )
    }
    snapshots = {
        int(r["game_id"]): r
        for r in select_all(
            "game_snapshots",
            "game_id,reviews_total,positive_percent",
            filters={"date": _iso(today)},
        )
    }
    insights = {
        int(r["game_id"]): r
        for r in select_all("review_insights", "*", filters={"date": _iso(today)})
    }
    # Дисквалифицированную игру разбирать повторно незачем: она не станет
    # подходящей завтра, а вызов стоит денег.
    disqualified = {
        int(r["game_id"])
        for r in select_all("clone_reports", "game_id,disqualified")
        if r.get("disqualified")
    }
    done = {
        int(r["game_id"])
        for r in select_all("clone_reports", "game_id", filters={"date": _iso(today)})
    }

    hunter = CloneHunter(llm=_llm())
    stats: dict[str, Any] = {"reports": 0, "disqualified": 0, "partial": False}
    rows: list[dict[str, Any]] = []

    for target in targets:
        game_id = int(target["game_id"])
        game = games.get(game_id)
        if game is None or game_id in done or game_id in disqualified:
            continue

        snap = snapshots.get(game_id, {})
        insight = insights.get(game_id)
        try:
            report = hunter.analyse(
                name=game["name"],
                description=game.get("short_desc") or "",
                tags=game.get("steam_tags") or [],
                price_cents=game.get("price_cents"),
                reviews_total=snap.get("reviews_total"),
                positive_percent=agg.as_float(snap.get("positive_percent")),
                velocity_7d=agg.as_float(target.get("velocity_7d")),
                review_insights=_insight_brief(insight),
            )
        except BudgetExceeded:
            log.warning("бюджет LLM исчерпан на Clone Hunter")
            stats["partial"] = "бюджет исчерпан на Clone Hunter"
            break
        except Exception:
            log.exception("Clone Hunter упал, game_id=%s", game_id)
            continue

        if report.get("disqualified"):
            stats["disqualified"] += 1

        rows.append(
            {
                "game_id": game_id,
                "date": _iso(today),
                "core_loop": report.get("core_loop"),
                "meta_loop": report.get("meta_loop"),
                "progression": report.get("progression"),
                "retention_mechanics": report.get("retention_mechanics"),
                "monetization": report.get("monetization"),
                "gameplay_complexity": report.get("gameplay_complexity"),
                "graphics_complexity": report.get("graphics_complexity"),
                "animation_complexity": report.get("animation_complexity"),
                "backend_complexity": report.get("backend_complexity"),
                "content_complexity": report.get("content_complexity"),
                "prototype_days_min": report.get("prototype_days_min"),
                "prototype_days_max": report.get("prototype_days_max"),
                "buildability": report.get("buildability"),
                "why_commercial": report.get("why_commercial"),
                "abstract_pattern": report.get("abstract_pattern"),
                "concepts": report.get("concepts", []),
                "differentiation": report.get("differentiation"),
                "disqualified": bool(report.get("disqualified")),
                "disqualified_reason": report.get("disqualified_reason"),
                "model": _llm().analyst_model,
            }
        )
        stats["reports"] += 1

    upsert("clone_reports", rows, on_conflict="game_id,date")
    return stats


def _insight_brief(insight: dict[str, Any] | None) -> dict[str, Any]:
    if not insight:
        return {}
    return {
        "complaints": insight.get("complaints", []),
        "requested_features": insight.get("requested_features", []),
        "retention_problems": insight.get("retention_problems", []),
        "language_patterns": insight.get("language_patterns", []),
        "unmet_need_strength": insight.get("unmet_need_strength"),
    }


def stage_chief_analyst(today: date) -> dict[str, Any]:
    """Отобрать до 5 возможностей и записать в opportunities.

    Модель отбирает и объясняет. Итоговый балл считает код: если позволить
    модели ставить оценку, вчерашние возможности станет не с чем сравнивать —
    шкала будет плавать вместе с настроением модели.
    """
    cfg = load_config()
    limits = cfg.limits
    scoring_cfg = cfg.scoring
    max_per_day = int(limits.get("max_opportunities_per_day", 5))

    mech_rows = select_all("mechanic_snapshots", "*", filters={"date": _iso(today)})
    by_taxonomy = {int(r["taxonomy_id"]): r for r in mech_rows}
    taxonomy = {
        int(r["id"]): r for r in select_all("taxonomy", "id,slug,label,kind,build_prior")
    }
    significant = [r for r in mech_rows if r.get("is_significant")]
    if not significant:
        return {"opportunities": 0, "note": "значимых механик нет — тихий день"}

    signals = _top_anomalies(today, 20)
    games = {
        int(g["id"]): g
        for g in select_all("games", "id,steam_appid,name,url,steam_tags,release_date")
    }
    snapshots = {
        int(r["game_id"]): r
        for r in select_all(
            "game_snapshots",
            "game_id,reviews_total,positive_percent",
            filters={"date": _iso(today)},
        )
    }
    reports = [
        r
        for r in select_all("clone_reports", "*", filters={"date": _iso(today)})
        if not r.get("disqualified")
    ]
    insights = {
        int(r["game_id"]): r
        for r in select_all("review_insights", "*", filters={"date": _iso(today)})
    }
    demand_posts = select_all(
        "reddit_posts",
        "id,title,subreddit,permalink,demand_phrase,created_at_utc",
        filters={"is_demand": True},
        gte={"created_at_utc": _iso(today - timedelta(days=7))},
        order="created_at_utc",
        desc=True,
        limit=60,
    )

    demand_tags = _taxonomy_tags(demand_posts)

    prototypes_this_week = len(
        select_all(
            "decisions",
            "id,decision,decided_at",
            filters={"decision": "prototype"},
            gte={"decided_at": _iso(today - timedelta(days=7))},
        )
    )
    slots_left = max(
        0,
        int(limits.get("max_prototype_decisions_per_week", 1)) - prototypes_this_week,
    )

    game_mechanics: dict[int, list[str]] = defaultdict(list)
    mechanic_games: dict[int, list[int]] = defaultdict(list)
    for link in select_all("game_taxonomy", "game_id,taxonomy_id"):
        tax_row = taxonomy.get(int(link["taxonomy_id"]))
        if tax_row is None:
            continue
        game_mechanics[int(link["game_id"])].append(str(tax_row["slug"]))
        mechanic_games[int(link["taxonomy_id"])].append(int(link["game_id"]))

    payload_mechanics = [
        {
            "slug": taxonomy.get(int(r["taxonomy_id"]), {}).get("slug"),
            "label": taxonomy.get(int(r["taxonomy_id"]), {}).get("label"),
            "trend_score": r.get("trend_score"),
            "status": r.get("status"),
            "steam_score": r.get("steam_score"),
            "reddit_score": r.get("reddit_score"),
            "competition_score": r.get("competition_score"),
            "steam_games_n": r.get("steam_games_n"),
            "reddit_mentions": r.get("reddit_mentions"),
            "reddit_demand_n": r.get("reddit_demand_n"),
            "notes": r.get("notes"),
        }
        for r in sorted(significant, key=lambda r: -(r.get("trend_score") or 0))
    ]
    payload_games = [
        {
            "name": games[int(s["game_id"])]["name"],
            "steam_appid": games[int(s["game_id"])]["steam_appid"],
            "mechanics": game_mechanics.get(int(s["game_id"]), []),
            "reviews_total": snapshots.get(int(s["game_id"]), {}).get("reviews_total"),
            "positive_percent": snapshots.get(int(s["game_id"]), {}).get(
                "positive_percent"
            ),
            "velocity_7d": s.get("velocity_7d"),
            "days_since_release": s.get("days_since_release"),
            "why": s.get("anomaly_reason"),
        }
        for s in signals
        if int(s["game_id"]) in games
    ]
    payload_reports = [
        {
            "game": games.get(int(r["game_id"]), {}).get("name"),
            "core_loop": r.get("core_loop"),
            "abstract_pattern": r.get("abstract_pattern"),
            "buildability": r.get("buildability"),
            "differentiation": r.get("differentiation"),
            "prototype_days": [r.get("prototype_days_min"), r.get("prototype_days_max")],
            "concepts": r.get("concepts", []),
            "what_players_ask": (insights.get(int(r["game_id"])) or {}).get(
                "requested_features", []
            ),
        }
        for r in reports
    ]
    payload_demand = [
        {
            "title": p["title"],
            "subreddit": p["subreddit"],
            "phrase": p.get("demand_phrase"),
            "permalink": p.get("permalink"),
        }
        for p in demand_posts
    ]

    analyst = ChiefAnalyst(llm=_llm())
    try:
        verdict = analyst.decide(
            date_iso=_iso(today),
            mechanics=payload_mechanics,
            anomaly_games=payload_games,
            clone_reports=payload_reports,
            demand_posts=payload_demand,
            prototypes_this_week=prototypes_this_week,
        )
    except BudgetExceeded:
        log.warning("бюджет LLM исчерпан до Chief Analyst")
        return {"opportunities": 0, "partial": "бюджет исчерпан до Chief Analyst"}

    slug_to_taxonomy = {str(r["slug"]): int(r["id"]) for r in taxonomy.values()}
    name_to_game = {str(g["name"]).lower(): gid for gid, g in games.items()}
    report_by_game = {int(r["game_id"]): r for r in reports}

    scored: list[dict[str, Any]] = []
    skipped: list[str] = []

    for item in verdict.get("opportunities", [])[:max_per_day]:
        taxonomy_id = slug_to_taxonomy.get(str(item.get("taxonomy_slug") or ""))
        if taxonomy_id is None:
            skipped.append(f"{item.get('title')}: slug вне справочника")
            continue
        mech = by_taxonomy.get(taxonomy_id)
        if mech is None or not mech.get("is_significant"):
            skipped.append(f"{item.get('title')}: механика незначима")
            continue

        source_ids = [
            name_to_game[str(n).lower()]
            for n in item.get("source_game_names", [])
            if str(n).lower() in name_to_game
        ]
        candidates = source_ids or mechanic_games.get(taxonomy_id, [])
        report = next(
            (report_by_game[gid] for gid in candidates if gid in report_by_game), None
        )
        strengths = [
            agg.as_float((insights.get(gid) or {}).get("unmet_need_strength"))
            for gid in candidates
        ]
        unmet = max([s for s in strengths if s is not None], default=None)

        build_prior = taxonomy.get(taxonomy_id, {}).get("build_prior")
        buildability = buildability_to_unit(
            report.get("buildability") if report else build_prior
        )
        result = agg.score_opportunity(
            trend=agg.as_float(mech.get("trend_score")),
            demand=agg.demand_unit(
                demand_posts_7d=int(mech.get("reddit_demand_n") or 0),
                unmet_need_strength=unmet,
                posts_ceiling=int(limits.get("demand_posts_ceiling", 20)),
            ),
            buildability=buildability,
            headroom=agg.as_float(mech.get("competition_score")),
            differentiation=(
                agg.as_float(report.get("differentiation")) if report else None
            ),
            scoring_cfg=scoring_cfg,
            prototype_slots_left=slots_left,
        )
        if result["score"] is None:
            skipped.append(f"{item.get('title')}: не из чего считать балл")
            continue

        scored.append(
            {
                "item": item,
                "taxonomy_id": taxonomy_id,
                "result": result,
                "report": report,
                "source_ids": source_ids or candidates[:5],
                "mech": mech,
                # Именно те посты, по которым видно спрос на эту механику.
                # Через месяц без ссылок будет не понять, откуда взялся вывод.
                "posts": [
                    p
                    for p in demand_posts
                    if taxonomy_id in demand_tags.get(int(p["id"]), set())
                ][:5],
            }
        )

    scored.sort(key=lambda s: -s["result"]["score"])

    rows: list[dict[str, Any]] = []
    for rank, entry in enumerate(scored, 1):
        item = entry["item"]
        result = entry["result"]
        report = entry["report"]
        components = result["components"]
        rows.append(
            {
                "date": _iso(today),
                "rank": rank,
                "title": item.get("title") or "без названия",
                "taxonomy_id": entry["taxonomy_id"],
                "trend_score": agg.as_float(entry["mech"].get("trend_score")),
                "demand_score": _pct(components["demand"]),
                "buildability_score": _pct(components["buildability"]),
                "clone_score": _pct(components["differentiation"]),
                "competition_score": _pct(components["headroom"]),
                "opportunity_score": result["score"],
                "suggested_decision": result["decision"],
                "reasoning": item.get("reasoning") or "",
                "concept": item.get("concept"),
                "concept_pitch": item.get("concept_pitch"),
                "evidence": {
                    "explain": result["explain"],
                    "risk": item.get("risk"),
                    "model_decision": item.get("decision"),
                    "prototype_slots_left": slots_left,
                    "mechanic": {
                        "slug": taxonomy.get(entry["taxonomy_id"], {}).get("slug"),
                        "trend_score": entry["mech"].get("trend_score"),
                        "status": entry["mech"].get("status"),
                        "reddit_mentions_7d": entry["mech"].get("reddit_mentions"),
                        "reddit_demand_7d": entry["mech"].get("reddit_demand_n"),
                        "steam_games_n": entry["mech"].get("steam_games_n"),
                        "notes": entry["mech"].get("notes"),
                    },
                    "games": [
                        {
                            "name": games[gid]["name"],
                            "url": games[gid].get("url"),
                            "steam_appid": games[gid]["steam_appid"],
                            "reviews_total": snapshots.get(gid, {}).get("reviews_total"),
                        }
                        for gid in entry["source_ids"]
                        if gid in games
                    ],
                    "reddit": [
                        {"title": p["title"], "permalink": p.get("permalink")}
                        for p in entry["posts"]
                    ],
                    "watchlist": verdict.get("watchlist", []),
                    "rejected_note": verdict.get("rejected_note"),
                },
                "source_game_ids": entry["source_ids"],
                "clone_report_id": int(report["id"]) if report else None,
            }
        )

    written = upsert_returning("opportunities", rows, on_conflict="date,rank")
    _drop_stale_opportunities(today, len(rows))

    return {
        "opportunities": len(written),
        "skipped": skipped,
        "prototype_slots_left": slots_left,
        "rejected_note": verdict.get("rejected_note"),
    }


def _pct(value: float | None) -> float | None:
    """Компоненты хранятся в той же шкале 0..100, что и итоговый балл."""
    return None if value is None else round(value * 100, 2)


def _drop_stale_opportunities(today: date, keep: int) -> None:
    """Вчерашний хвост за сегодняшнюю дату убираем, но только неотсмотренный.

    Если по возможности уже принято решение, строку трогать нельзя: таблица
    decisions — это обучающая выборка, и терять её из-за повторного прогона
    недопустимо.
    """
    stale = [
        int(r["id"])
        for r in select_all(
            "opportunities", "id,rank", filters={"date": _iso(today)}
        )
        if int(r["rank"]) > keep
    ]
    if not stale:
        return
    decided = {
        int(r["opportunity_id"])
        for r in select_all(
            "decisions", "opportunity_id", filters={"opportunity_id": stale}
        )
    }
    delete_ids("opportunities", "id", [i for i in stale if i not in decided])


def stage_predictions(today: date) -> dict[str, Any]:
    """Поставить новые прогнозы и разрешить созревшие.

    Важно: прогноз проверяется ВНЕШНИМ наблюдаемым событием, а не собственным
    будущим баллом. Проверять «score вырос с 77 до 89 → CORRECT» бессмысленно:
    это автокорреляция, система оценивает себя своей же оценкой.
    """
    resolved = _resolve_predictions(today)

    mech_rows = select_all("mechanic_snapshots", "*", filters={"date": _iso(today)})
    taxonomy = {int(r["id"]): r for r in select_all("taxonomy", "id,slug,label")}
    competition = {
        int(r["taxonomy_id"]): r
        for r in select_all(
            "competition_snapshots",
            "taxonomy_id,releases_90d",
            filters={"date": _iso(today)},
        )
    }
    already = {
        (int(r["taxonomy_id"]), int(r["horizon_days"]))
        for r in select_all(
            "predictions", "taxonomy_id,horizon_days", filters={"made_on": _iso(today)}
        )
    }

    rows: list[dict[str, Any]] = []
    for mech in mech_rows:
        if not mech.get("is_significant"):
            continue
        if mech.get("status") not in ("rising", "strong", "hot"):
            continue
        taxonomy_id = int(mech["taxonomy_id"])
        label = taxonomy.get(taxonomy_id, {}).get("label", "механика")
        score = agg.as_float(mech.get("trend_score"))

        if (taxonomy_id, 7) not in already:
            baseline = int(mech.get("reddit_demand_n") or 0)
            target = agg.growth_target(baseline, factor=1.2, minimum_step=2)
            rows.append(
                {
                    "taxonomy_id": taxonomy_id,
                    "made_on": _iso(today),
                    "horizon_days": 7,
                    "resolve_on": _iso(today + timedelta(days=7)),
                    "claim": (
                        f"«{label}»: за следующую неделю постов с формулировкой "
                        f"спроса будет не меньше {target} (сейчас {baseline})"
                    ),
                    "observable": {
                        "metric": "reddit_demand_posts",
                        "op": ">=",
                        "value": target,
                        "window_days": 7,
                    },
                    "score_at_making": score,
                }
            )

        if (taxonomy_id, 30) not in already:
            releases = int((competition.get(taxonomy_id) or {}).get("releases_90d") or 0)
            target = 2 if releases >= 15 else 1
            rows.append(
                {
                    "taxonomy_id": taxonomy_id,
                    "made_on": _iso(today),
                    "horizon_days": 30,
                    "resolve_on": _iso(today + timedelta(days=30)),
                    "claim": (
                        f"«{label}»: за месяц выйдет не меньше {target} новых игр "
                        f"этой механики, добравшихся до 1000 отзывов"
                    ),
                    "observable": {
                        "metric": "new_games_with_1000_reviews",
                        "op": ">=",
                        "value": target,
                        "window_days": 30,
                        "reviews_threshold": 1000,
                    },
                    "score_at_making": score,
                }
            )

    insert_rows("predictions", rows)
    return {"made": len(rows), **resolved}


def _resolve_predictions(today: date) -> dict[str, Any]:
    due = select_all(
        "predictions",
        "*",
        filters={"outcome": "pending"},
        lte={"resolve_on": _iso(today)},
    )
    if not due:
        return {"resolved": 0}

    links = select_all("game_taxonomy", "game_id,taxonomy_id")
    games_by_taxonomy: dict[int, list[int]] = defaultdict(list)
    for link in links:
        games_by_taxonomy[int(link["taxonomy_id"])].append(int(link["game_id"]))

    release_dates = {
        int(g["id"]): agg.as_date(g.get("release_date"))
        for g in select_all("games", "id,release_date")
    }
    reviews = _latest_reviews(today)

    posts = select_all(
        "reddit_posts",
        "id,created_at_utc,is_demand",
        filters={"is_demand": True},
        gte={"created_at_utc": _iso(today - timedelta(days=45))},
    )
    post_tags = _taxonomy_tags(posts)

    outcomes = {"correct": 0, "wrong": 0, "unresolvable": 0}
    for prediction in due:
        observable = prediction.get("observable") or {}
        taxonomy_id = int(prediction["taxonomy_id"])
        made_on = agg.as_date(prediction.get("made_on"))
        resolve_on = agg.as_date(prediction.get("resolve_on")) or today
        value: float | None = None

        if observable.get("metric") == "reddit_demand_posts":
            value = sum(
                1
                for p in posts
                if taxonomy_id in post_tags.get(int(p["id"]), set())
                and made_on is not None
                and made_on < (agg.as_date(p.get("created_at_utc")) or date.min)
                <= resolve_on
            )
        elif observable.get("metric") == "new_games_with_1000_reviews":
            threshold = int(observable.get("reviews_threshold", 1000))
            value = sum(
                1
                for gid in games_by_taxonomy.get(taxonomy_id, [])
                if made_on is not None
                and (release_dates.get(gid) or date.min) >= made_on
                and (reviews.get(gid) or 0) >= threshold
            )

        outcome = agg.evaluate_observable(observable, value)
        outcomes[outcome] = outcomes.get(outcome, 0) + 1
        client().table("predictions").update(
            {
                "outcome": outcome,
                "observed_value": {"value": value, "checked_on": _iso(today)},
                "resolved_at": _now(),
            }
        ).eq("id", prediction["id"]).execute()

    return {"resolved": len(due), **outcomes}


STAGES = [
    ("steam", stage_steam),
    ("signals", stage_signals),
    ("reddit", stage_reddit),
    ("classify", stage_classify),
    ("competition", stage_competition),
    ("mechanic_scores", stage_mechanic_scores),
    ("review_mining", stage_review_mining),
    ("clone_hunter", stage_clone_hunter),
    ("chief_analyst", stage_chief_analyst),
    ("predictions", stage_predictions),
]


# ---------------------------------------------------------------------------
# Оркестрация
# ---------------------------------------------------------------------------


def run(today: date | None = None, only: list[str] | None = None) -> int:
    global _LLM
    _LLM = None

    today = today or date.today()
    cfg = load_config()
    enabled = cfg.stages
    run_id = insert_run()
    stats: dict[str, Any] = {}
    failed: list[str] = []

    try:
        for name, fn in STAGES:
            if only and name not in only:
                continue
            # Явно выключённые контуры пропускаем без ошибки.
            if name in enabled and not enabled[name]:
                log.info("стадия %s выключена в settings.yaml", name)
                stats[name] = {"skipped": True}
                continue

            log.info("→ стадия %s", name)
            try:
                stats[name] = fn(today)
            except NotImplementedError as exc:
                log.warning("стадия %s не реализована: %s", name, exc)
                stats[name] = {"not_implemented": True}
            except Exception as exc:
                # Одна упавшая стадия не должна валить весь ночной прогон:
                # частичные данные лучше, чем отсутствие данных.
                log.exception("стадия %s упала", name)
                stats[name] = {"error": str(exc)}
                failed.append(name)

        # Исчерпанный бюджет — не авария: прогон доходит до конца и помечается
        # частичным, чтобы утром было видно, что данные неполные.
        partial = [
            f"{name}: {value['partial']}"
            for name, value in stats.items()
            if isinstance(value, dict) and value.get("partial")
        ]
        status = "failed" if failed else "ok"
        note = None
        if failed:
            note = "упали стадии: " + ", ".join(failed)
        elif partial:
            note = "частичный прогон — " + "; ".join(partial)

        budget = _LLM.budget if _LLM else None
        finish_run(
            run_id,
            status=status,
            stats=stats,
            error=note,
            tokens=(budget.input_tokens + budget.output_tokens) if budget else None,
            cost=round(budget.spent_usd, 4) if budget else None,
        )
        return 1 if failed else 0

    except Exception as exc:
        finish_run(run_id, status="failed", stats=stats, error=str(exc))
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="Game Scout — ежедневный прогон")
    parser.add_argument("--date", help="YYYY-MM-DD, по умолчанию сегодня")
    parser.add_argument("--only", nargs="*", help="запустить только указанные стадии")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    target = date.fromisoformat(args.date) if args.date else None
    return run(target, args.only)


if __name__ == "__main__":
    sys.exit(main())
