"""Склейка сырых строк БД в строки стадий.

Ни одна функция здесь не ходит в сеть и в БД: на вход — списки словарей ровно
в том виде, в каком их отдаёт Supabase, на выход — готовые строки для upsert.
Разделение не косметическое: без него стадии пайплайна проверяются только на
живой базе, то есть фактически никак, а ошибка в агрегате не падает — она
молча выдаёт правдоподобные числа (ровно та же ловушка, что и в signals.py).

Вся математика берётся из signals/scoring/competition. Здесь только сборка.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from . import competition as comp
from . import scoring, solo
from . import signals as sig

# ---------------------------------------------------------------------------
# Мелочи
# ---------------------------------------------------------------------------


def as_date(value: Any) -> date | None:
    """Supabase отдаёт даты строками, а timestamptz — с зоной и 'Z'."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    try:
        if len(text) == 10:
            return date.fromisoformat(text)
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def as_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def mean_or_none(values: Iterable[float | None]) -> float | None:
    items = [v for v in values if v is not None]
    return sum(items) / len(items) if items else None


# ---------------------------------------------------------------------------
# Сигналы по играм
# ---------------------------------------------------------------------------


def snapshot_series(
    snapshots: Sequence[Mapping[str, Any]],
) -> dict[int, dict[date, int]]:
    """game_id -> {дата: накопительное число отзывов}."""
    out: dict[int, dict[date, int]] = {}
    for row in snapshots:
        day = as_date(row.get("date"))
        total = row.get("reviews_total")
        if day is None or total is None:
            continue
        out.setdefault(int(row["game_id"]), {})[day] = int(total)
    return out


def _latest_field(
    snapshots: Sequence[Mapping[str, Any]], field_name: str
) -> dict[int, dict[date, Any]]:
    out: dict[int, dict[date, Any]] = {}
    for row in snapshots:
        day = as_date(row.get("date"))
        if day is None:
            continue
        out.setdefault(int(row["game_id"]), {})[day] = row.get(field_name)
    return out


def game_signal_rows(
    *,
    today: date,
    snapshots: Sequence[Mapping[str, Any]],
    release_dates: Mapping[int, date | None],
    rules: Mapping[str, float],
    tags: Mapping[int, Sequence[str]] | None = None,
    build_priors: Mapping[int, Sequence[int | None]] | None = None,
    solo_cfg: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Строки game_signals за `today`.

    Когорта для перцентилей — игры, у которых есть замер именно за сегодня.
    Не за всю историю: скорость января и скорость августа несопоставимы,
    и перцентиль по всей истории превратится в медленный дрейф.
    """
    series = snapshot_series(snapshots)
    positive = _latest_field(snapshots, "positive_percent")

    cohort = [gid for gid, points in series.items() if today in points]
    if not cohort:
        return []

    raw: dict[int, dict[str, Any]] = {}
    for gid in cohort:
        deltas = sig.daily_deltas(series[gid])
        v24 = sig.velocity(deltas, today, 1)
        v7 = sig.velocity(deltas, today, 7)
        v28 = sig.velocity(deltas, today, 28)
        accel = sig.acceleration(deltas, today, 7)

        released = release_dates.get(gid)
        days_since = (today - released).days if released else None

        pos_now = as_float(positive.get(gid, {}).get(today))
        pos_week = as_float(positive.get(gid, {}).get(today - timedelta(days=7)))

        raw[gid] = {
            "game_id": gid,
            "date": today.isoformat(),
            "velocity_24h": _round(v24),
            "velocity_7d": _round(v7),
            "velocity_28d": _round(v28),
            "acceleration": _round(accel, 4),
            "rating_change_7d": (
                round(pos_now - pos_week, 2)
                if pos_now is not None and pos_week is not None
                else None
            ),
            "rank_change_7d": None,
            "days_since_release": days_since,
            "_reviews_total": series[gid][today],
            "_positive_percent": pos_now,
        }

    vel_pct = sig.percentile_ranks(
        {str(gid): raw[gid]["velocity_7d"] for gid in cohort}
    )
    acc_pct = sig.percentile_ranks(
        {str(gid): raw[gid]["acceleration"] for gid in cohort}
    )

    rows: list[dict[str, Any]] = []
    for gid in cohort:
        row = raw[gid]
        row["velocity_pct"] = _round(vel_pct.get(str(gid)), 4)
        row["acceleration_pct"] = _round(acc_pct.get(str(gid)), 4)

        is_anomaly, reason = sig.detect_anomaly(
            reviews_total=row.pop("_reviews_total"),
            velocity_7d=row["velocity_7d"],
            positive_percent=row.pop("_positive_percent"),
            days_since_release=row["days_since_release"],
            velocity_pct=row["velocity_pct"],
            rules=rules,
        )
        row["is_anomaly"] = is_anomaly
        row["anomaly_reason"] = reason

        # Оценка «потянет ли один человек». Считается по тегам и справочнику,
        # без модели, поэтому есть у всех игр, а не только у аномалий.
        if solo_cfg is not None:
            row.update(
                solo.score_game(
                    tags=(tags or {}).get(gid, []),
                    build_priors=(build_priors or {}).get(gid, []),
                    velocity_pct=row["velocity_pct"],
                    acceleration=row["acceleration"],
                    positive_percent=as_float(positive.get(gid, {}).get(today)),
                    config=solo_cfg,
                )
            )
        rows.append(row)

    return rows


def _round(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value, digits)


# ---------------------------------------------------------------------------
# Конкуренция
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NicheGame:
    """Игра в нише: только то, что нужно для насыщения."""

    release_date: date | None
    reviews_total: int | None


def competition_rows(
    *,
    today: date,
    games_by_mechanic: Mapping[int, Sequence[NicheGame]],
    releases_ceiling: int = 60,
) -> list[dict[str, Any]]:
    """Строки competition_snapshots.

    Отдельного источника не нужно: и число релизов, и успешность когорты
    считаются по уже собранным Steam-данным.
    """
    rows: list[dict[str, Any]] = []
    for taxonomy_id, games in games_by_mechanic.items():
        recent = [
            g
            for g in games
            if g.release_date is not None and (today - g.release_date).days <= 90
        ]
        year = [
            g
            for g in games
            if g.release_date is not None and (today - g.release_date).days <= 365
        ]
        median, top = comp.cohort_stats(
            [g.reviews_total for g in recent if g.reviews_total is not None]
        )
        rows.append(
            {
                "taxonomy_id": taxonomy_id,
                "date": today.isoformat(),
                "releases_90d": len(recent),
                "releases_365d": len(year),
                "median_reviews_90d": median,
                "top_reviews_90d": top,
                "saturation": comp.saturation(
                    releases_90d=len(recent),
                    median_reviews_90d=median,
                    top_reviews_90d=top,
                    releases_ceiling=releases_ceiling,
                ),
            }
        )
    return rows


# ---------------------------------------------------------------------------
# Упоминания на Reddit
# ---------------------------------------------------------------------------


@dataclass
class MentionWindow:
    last_24h: int = 0
    last_7d: int = 0
    prev_7d: int = 0
    last_30d: int = 0
    demand_7d: int = 0
    demand_30d: int = 0


def mention_windows(
    *,
    today: date,
    posts: Sequence[Mapping[str, Any]],
    tags: Mapping[Any, Iterable[int]],
) -> dict[int, MentionWindow]:
    """Упоминания механик по окнам — по СВОЕЙ базе постов.

    Считать запросами к поиску Reddit нельзя: он релевантностный и неполный,
    два одинаковых запроса в разные дни дают разное число результатов, и
    «рост упоминаний» окажется артефактом поиска, а не рынком.
    """
    out: dict[int, MentionWindow] = {}
    for post in posts:
        created = as_date(post.get("created_at_utc"))
        if created is None:
            continue
        age = (today - created).days
        if age < 0 or age >= 30:
            continue
        is_demand = bool(post.get("is_demand"))

        for taxonomy_id in tags.get(post.get("id"), ()):
            win = out.setdefault(int(taxonomy_id), MentionWindow())
            win.last_30d += 1
            if is_demand:
                win.demand_30d += 1
            if age < 1:
                win.last_24h += 1
            if age < 7:
                win.last_7d += 1
                if is_demand:
                    win.demand_7d += 1
            elif age < 14:
                win.prev_7d += 1
    return out


# ---------------------------------------------------------------------------
# Баллы механик
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MechanicInput:
    taxonomy_id: int
    slug: str
    games_n: int = 0
    mean_velocity: float | None = None
    mentions: MentionWindow = field(default_factory=MentionWindow)
    saturation: float | None = None
    # trend_score прошлых дней по возрастанию даты, без сегодняшнего
    history: tuple[float, ...] = ()


def mention_growth(window: MentionWindow) -> float | None:
    """Наблюдаемый рост упоминаний. None, если упоминаний нет вовсе."""
    if window.last_7d == 0 and window.prev_7d == 0:
        return None
    # Знаменатель не меньше единицы: делить на ноль нельзя, а «было 0, стало 8»
    # — это рост, который стоит увидеть, просто он потом сядет усадкой.
    return window.last_7d / max(window.prev_7d, 1)


def trailing_days_at_or_above(scores: Sequence[float | None], threshold: float) -> int:
    """Сколько последних дней подряд балл держится выше порога.

    Однодневный всплеск почти всегда шум. Проверять надо именно «держится»,
    а не «сегодня вырос»: механика со стабильными 88 — не всплеск, хотя
    роста в ней сегодня нет.
    """
    streak = 0
    for value in reversed(scores):
        if value is None or value < threshold:
            break
        streak += 1
    return streak


def mechanic_status(
    score: float | None,
    *,
    history: Sequence[float],
    thresholds: Mapping[str, float],
    min_consecutive_days: int,
) -> str:
    if score is None:
        return "new"

    raw = sig.status_from_score(score, history=history, thresholds=thresholds)
    if raw not in ("rising", "strong", "hot"):
        return raw

    sustained = trailing_days_at_or_above(
        [*history, score], thresholds.get("rising", 60)
    )
    if sustained >= min_consecutive_days:
        return raw
    # Ещё не подтверждено временем: «new» — когда истории просто нет,
    # «watch» — когда история есть, но всплеск вчерашний.
    return "new" if len(history) < min_consecutive_days else "watch"


def mechanic_score_rows(
    *,
    today: date,
    items: Sequence[MechanicInput],
    scoring_cfg: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Строки mechanic_snapshots: компоненты, TrendScore, статус, значимость."""
    if not items:
        return []

    significance = scoring_cfg.get("significance", {})
    prior_weight = float(significance.get("shrinkage_prior_weight", 15))
    min_days = int(significance.get("min_consecutive_days_rising", 2))
    thresholds = scoring_cfg.get("status_thresholds", {})

    steam_pct = sig.percentile_ranks(
        {str(i.taxonomy_id): i.mean_velocity for i in items}
    )

    growth = {i.taxonomy_id: mention_growth(i.mentions) for i in items}
    known = [g for g in growth.values() if g is not None]
    # Среднее по всем механикам — то самое «среднее», к которому тянет усадка.
    prior = statistics.fmean(known) if known else 1.0
    shrunk = {
        i.taxonomy_id: (
            None
            if growth[i.taxonomy_id] is None
            else sig.shrink(
                observed=growth[i.taxonomy_id],
                prior=prior,
                n_observations=i.mentions.last_7d,
                prior_weight=prior_weight,
            )
        )
        for i in items
    }
    reddit_pct = sig.percentile_ranks(
        {str(i.taxonomy_id): shrunk[i.taxonomy_id] for i in items}
    )

    rows: list[dict[str, Any]] = []
    for item in items:
        key = str(item.taxonomy_id)
        steam = steam_pct.get(key)
        reddit = reddit_pct.get(key)

        trend = scoring.trend_score(
            steam=steam,
            reddit=reddit,
            # google остаётся None: контур выключен, а ноль вместо данных
            # молча занижал бы балл вместо честной перенормировки весов.
            google=None,
            config=scoring_cfg.get("trend", {}),
        )
        significant = sig.is_significant(
            reddit_mentions_7d=item.mentions.last_7d,
            steam_games_tracked=item.games_n,
            total_observations=item.mentions.last_30d + item.games_n,
            thresholds=significance,
        )
        status = mechanic_status(
            trend,
            history=list(item.history),
            thresholds=thresholds,
            min_consecutive_days=min_days,
        )

        rows.append(
            {
                "taxonomy_id": item.taxonomy_id,
                "date": today.isoformat(),
                "steam_games_n": item.games_n,
                "reddit_mentions": item.mentions.last_7d,
                "reddit_demand_n": item.mentions.demand_7d,
                "steam_score": _round(steam, 4),
                "reddit_score": _round(reddit, 4),
                "google_score": None,
                "competition_score": comp.headroom(item.saturation),
                "trend_score": trend,
                "status": status,
                "is_significant": significant,
                "notes": _mechanic_note(item, growth[item.taxonomy_id], significant),
            }
        )
    return rows


def _mechanic_note(
    item: MechanicInput, growth_value: float | None, significant: bool
) -> str | None:
    parts: list[str] = []
    if not significant:
        parts.append(
            f"мало данных: {item.mentions.last_7d} упоминаний за 7д, "
            f"{item.games_n} игр в отслеживании"
        )
    if growth_value is not None and item.mentions.last_7d >= 1:
        parts.append(
            f"упоминания {item.mentions.prev_7d}→{item.mentions.last_7d} "
            f"(x{growth_value:.2f} до усадки)"
        )
    if item.mean_velocity is not None:
        parts.append(f"средняя velocity игр {item.mean_velocity:.1f}/день")
    return "; ".join(parts) or None


# ---------------------------------------------------------------------------
# Возможности
# ---------------------------------------------------------------------------


def demand_unit(
    *,
    demand_posts_7d: int | None,
    unmet_need_strength: float | None,
    posts_ceiling: int = 20,
) -> float | None:
    """Компонента «неудовлетворённый спрос», 0..1.

    Считается по ДРУГИМ строкам, чем reddit-компонента TrendScore: там все
    упоминания, здесь только посты с формулировкой спроса и просьбы игроков
    из отзывов. Иначе Reddit вошёл бы в итоговый балл дважды — ровно та
    ошибка, из-за которой переписан скоринг.
    """
    parts: list[float] = []
    if demand_posts_7d is not None:
        parts.append(sig.log_scale(demand_posts_7d, posts_ceiling))
    if unmet_need_strength is not None:
        parts.append(sig.clamp(float(unmet_need_strength)))
    return sum(parts) / len(parts) if parts else None


DECISION_ORDER = ["ignore", "watch", "research", "prototype"]


def cap_decision(decision: str, ceiling: str) -> str:
    """Не выдать PROTOTYPE, когда недельный лимит уже выбран."""
    if decision not in DECISION_ORDER or ceiling not in DECISION_ORDER:
        return decision
    return (
        decision
        if DECISION_ORDER.index(decision) <= DECISION_ORDER.index(ceiling)
        else ceiling
    )


def score_opportunity(
    *,
    trend: float | None,
    demand: float | None,
    buildability: float | None,
    headroom: float | None,
    differentiation: float | None,
    scoring_cfg: Mapping[str, Any],
    prototype_slots_left: int = 1,
) -> dict[str, Any]:
    """Итоговый балл и решение считает КОД, а не модель.

    Модель отбирает и объясняет; если позволить ей ещё и ставить балл,
    сравнивать вчерашние возможности с сегодняшними станет нельзя.
    """
    opp_cfg = scoring_cfg.get("opportunity", {})
    components = {
        "trend": None if trend is None else trend / 100,
        "demand": demand,
        "buildability": buildability,
        "headroom": headroom,
        "differentiation": differentiation,
    }
    score = scoring.opportunity_score(
        trend=trend,
        demand=demand,
        buildability=buildability,
        headroom=headroom,
        differentiation=differentiation,
        config=opp_cfg,
    )
    decision = sig.decision_from_score(
        score or 0.0, scoring_cfg.get("decision_thresholds", {})
    )
    if prototype_slots_left <= 0:
        decision = cap_decision(decision, "research")

    return {
        "score": score,
        "decision": decision,
        "components": components,
        "explain": scoring.explain(components, opp_cfg.get("weights", {})),
    }


# ---------------------------------------------------------------------------
# Прогнозы
# ---------------------------------------------------------------------------

OPS = {
    ">=": lambda a, b: a >= b,
    ">": lambda a, b: a > b,
    "<=": lambda a, b: a <= b,
    "<": lambda a, b: a < b,
    "==": lambda a, b: a == b,
}


def evaluate_observable(observable: Mapping[str, Any], value: float | None) -> str:
    """pending -> correct / wrong / unresolvable.

    Прогноз проверяется ВНЕШНИМ событием: числом новых релизов, числом игр,
    добравшихся до порога отзывов, числом постов со спросом. Сравнивать
    прогноз с собственным будущим баллом нельзя — система оценивала бы себя
    своей же оценкой, и точность всегда выходила бы отличной.
    """
    op = OPS.get(str(observable.get("op")))
    target = as_float(observable.get("value"))
    if op is None or target is None or value is None:
        return "unresolvable"
    return "correct" if op(value, target) else "wrong"


def growth_target(baseline: int, *, factor: float = 1.2, minimum_step: int = 2) -> int:
    """Порог для прогноза: заметно выше базы, но не ниже минимального шага.

    Без минимального шага прогноз «упоминаний будет >= 1» проходит всегда и
    ничего не проверяет.
    """
    return max(int(baseline * factor + 0.999), baseline + minimum_step, minimum_step)


# ---------------------------------------------------------------------------
# Бэкфилл
# ---------------------------------------------------------------------------


def drop_live_dates(
    rows: Sequence[Mapping[str, Any]], live_dates: Iterable[str]
) -> list[dict[str, Any]]:
    """Живой замер за дату всегда выигрывает у восстановленного.

    Бэкфилл считает накопительный итог вычитанием из сегодняшнего total —
    это оценка. Перетереть ею фактический замер значит ухудшить данные,
    причём незаметно.
    """
    blocked = set(live_dates)
    return [dict(r) for r in rows if r.get("date") not in blocked]
