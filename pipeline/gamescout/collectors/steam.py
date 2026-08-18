"""Steam collector.

Все эндпоинты публичные и неофициальные — ключ API не нужен, но и гарантий
нет. Лимиты жёсткие (примерно 200 запросов / 5 мин на IP для appdetails),
поэтому rate limiter обязателен, иначе получишь 429 и временный бан.

Реализовано полностью:
  * обнаружение новых релизов и Popular Upcoming;
  * сводка по отзывам (total / positive / negative);
  * детали приложения (теги, цена, дата, картинка);
  * постраничная выгрузка отзывов курсором.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import requests
from bs4 import BeautifulSoup

from ..config import load_config

log = logging.getLogger(__name__)

STORE = "https://store.steampowered.com"
SEARCH_URL = f"{STORE}/search/results/"
APPDETAILS_URL = f"{STORE}/api/appdetails"
APPREVIEWS_URL = f"{STORE}/appreviews/{{appid}}"


class RateLimiter:
    """Простой равномерный ограничитель. Без него Steam банит IP."""

    def __init__(self, per_minute: int) -> None:
        self.min_interval = 60.0 / max(per_minute, 1)
        self._last = 0.0

    def wait(self) -> None:
        elapsed = time.monotonic() - self._last
        if elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)
        self._last = time.monotonic()


@dataclass
class SteamGame:
    appid: int
    name: str
    release_date: date | None = None
    is_released: bool = True
    price_cents: int | None = None
    tags: list[str] = field(default_factory=list)
    developer: str | None = None
    publisher: str | None = None
    short_desc: str | None = None
    header_image: str | None = None
    url: str | None = None


@dataclass
class PageDetails:
    """То, что есть только в HTML страницы игры."""

    tags: list[str] = field(default_factory=list)
    # Раскрытие про генеративный ИИ. None — раздела на странице нет.
    ai_disclosure: str | None = None


@dataclass
class ReviewSummary:
    total: int
    positive: int
    negative: int

    @property
    def positive_percent(self) -> float | None:
        return round(100 * self.positive / self.total, 2) if self.total else None


@dataclass
class SteamReview:
    review_id: str
    language: str | None
    body: str
    voted_up: bool
    votes_helpful: int
    playtime_minutes: int | None
    created_at: datetime


class SteamClient:
    def __init__(self) -> None:
        cfg = load_config().steam
        http = cfg.get("http", {})
        self.cfg = cfg
        self.limiter = RateLimiter(http.get("requests_per_minute", 30))
        self.timeout = http.get("timeout_seconds", 20)
        self.max_retries = http.get("max_retries", 4)
        self.backoff = http.get("backoff_base_seconds", 2)
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": http.get("user_agent", "game-scout/0.1"),
                "Accept-Language": "en-US,en;q=0.9",
            }
        )
        # Обход возрастного гейта, иначе часть страниц отдаёт заглушку.
        self.session.cookies.set("birthtime", "283993201", domain="store.steampowered.com")
        self.session.cookies.set("lastagecheckage", "1-January-1979", domain="store.steampowered.com")
        self.session.cookies.set("wants_mature_content", "1", domain="store.steampowered.com")

    # -- низкий уровень ----------------------------------------------------

    def _get(self, url: str, params: dict[str, Any] | None = None) -> requests.Response:
        last_error: Exception | None = None
        for attempt in range(self.max_retries):
            self.limiter.wait()
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
            except requests.RequestException as exc:  # сеть моргнула
                last_error = exc
                time.sleep(self.backoff * (2**attempt))
                continue

            if resp.status_code == 429:
                sleep_for = self.backoff * (2 ** (attempt + 2))
                log.warning("429 от Steam, пауза %s c", sleep_for)
                time.sleep(sleep_for)
                continue
            if resp.status_code >= 500:
                time.sleep(self.backoff * (2**attempt))
                continue
            resp.raise_for_status()
            return resp

        raise RuntimeError(f"Steam не ответил после {self.max_retries} попыток: {url}") from last_error

    def _get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        resp = self._get(url, params)
        try:
            return resp.json()
        except ValueError as exc:
            raise RuntimeError(f"невалидный JSON от {resp.url}") from exc

    # -- обнаружение -------------------------------------------------------

    def discover(self, *, unreleased: bool = False, max_games: int = 400) -> list[int]:
        """Список appid из поиска магазина.

        Steam отдаёт результаты как HTML внутри JSON (`results_html`),
        структурированного эндпоинта не существует. Парсим data-ds-appid.
        """
        appids: list[int] = []
        seen: set[int] = set()
        page_size = 50

        params: dict[str, Any] = {
            "sort_by": "Released_DESC",
            "category1": 998,        # только игры, без DLC и софта
            "infinite": 1,
            "json": 1,
            "count": page_size,
            "supportedlang": "english",
        }
        if unreleased:
            params["filter"] = "comingsoon"
            params["sort_by"] = "Released_ASC"

        start = 0
        while len(appids) < max_games:
            params["start"] = start
            data = self._get_json(SEARCH_URL, params)
            html = data.get("results_html") or ""
            if not html.strip():
                break

            soup = BeautifulSoup(html, "html.parser")
            rows = soup.select("a[data-ds-appid]")
            if not rows:
                break

            for row in rows:
                raw = row.get("data-ds-appid", "")
                # у бандлов тут может быть список через запятую — берём первый
                first = str(raw).split(",")[0].strip()
                if not first.isdigit():
                    continue
                appid = int(first)
                if appid not in seen:
                    seen.add(appid)
                    appids.append(appid)

            start += page_size
            if start >= int(data.get("total_count") or 0):
                break

        log.info("discover(unreleased=%s): %s appid", unreleased, len(appids))
        return appids[:max_games]

    # -- детали ------------------------------------------------------------

    def app_details(self, appid: int) -> SteamGame | None:
        data = self._get_json(
            APPDETAILS_URL, {"appids": appid, "cc": "us", "l": "english"}
        )
        entry = (data or {}).get(str(appid)) or {}
        if not entry.get("success"):
            return None
        d = entry.get("data") or {}
        if d.get("type") != "game":
            return None

        release = d.get("release_date") or {}
        return SteamGame(
            appid=appid,
            name=d.get("name") or f"app {appid}",
            release_date=_parse_release_date(release.get("date")),
            is_released=not release.get("coming_soon", False),
            price_cents=(d.get("price_overview") or {}).get("initial"),
            tags=[g.get("description") for g in (d.get("genres") or []) if g.get("description")],
            developer=", ".join(d.get("developers") or []) or None,
            publisher=", ".join(d.get("publishers") or []) or None,
            short_desc=d.get("short_description"),
            header_image=d.get("header_image"),
            url=f"{STORE}/app/{appid}/",
        )

    def page_details(self, appid: int) -> PageDetails:
        """Всё, что есть только в HTML страницы, за один запрос.

        appdetails отдаёт только жанры («Indie», «Casual»), которые для
        поиска механик бесполезны. Реальная информация — в пользовательских
        тегах, а они есть только на странице. Там же лежит раскрытие про
        генеративный ИИ: Steam требует его от разработчиков, и это отдельный
        интересный срез — видно, какие игры с ИИ реально продаются.
        """
        soup = BeautifulSoup(self._get(f"{STORE}/app/{appid}/").text, "html.parser")

        tags = [a.get_text(strip=True) for a in soup.select("a.app_tag")]
        return PageDetails(
            tags=[t for t in tags if t and t != "+"],
            ai_disclosure=_parse_ai_disclosure(soup),
        )

    def user_tags(self, appid: int) -> list[str]:
        """Только теги. Оставлено ради простых вызовов и тестов."""
        return self.page_details(appid).tags

    def followers(self, appid: int) -> int | None:
        """Количество подписчиков страницы.

        Опережающий сигнал: у невышедших игр это единственный публичный
        прокси к вишлистам. Review velocity — запаздывающий индикатор,
        и на нём «ранние сигналы» поймать нельзя.
        """
        try:
            resp = self._get(f"https://steamcommunity.com/games/{appid}/announcements")
        except Exception:
            return None
        match = re.search(r"([\d,\.\s]+)\s*(?:Followers|подписчиков)", resp.text, re.I)
        if not match:
            return None
        digits = re.sub(r"[^\d]", "", match.group(1))
        return int(digits) if digits else None

    # -- отзывы ------------------------------------------------------------

    def review_summary(self, appid: int) -> ReviewSummary | None:
        data = self._get_json(
            APPREVIEWS_URL.format(appid=appid),
            {
                "json": 1,
                "num_per_page": 0,
                "language": "all",
                "purchase_type": "all",
                "filter": "all",
            },
        )
        summary = (data or {}).get("query_summary") or {}
        total = summary.get("total_reviews")
        if total is None:
            return None
        return ReviewSummary(
            total=total,
            positive=summary.get("total_positive", 0),
            negative=summary.get("total_negative", 0),
        )

    def iter_reviews(
        self, appid: int, *, max_reviews: int = 1000, filter_: str | None = None
    ) -> Iterator[SteamReview]:
        """Постраничная выгрузка отзывов курсором.

        filter=recent — сортировка по дате создания, убыванию. Именно это
        позволяет восстановить историю отзывов задним числом.
        """
        rev_cfg = self.cfg.get("reviews", {})
        cursor = "*"
        fetched = 0
        seen_cursors: set[str] = set()

        while fetched < max_reviews:
            data = self._get_json(
                APPREVIEWS_URL.format(appid=appid),
                {
                    "json": 1,
                    "filter": filter_ or rev_cfg.get("filter", "recent"),
                    "language": rev_cfg.get("language", "all"),
                    "purchase_type": rev_cfg.get("purchase_type", "all"),
                    "num_per_page": min(rev_cfg.get("num_per_page", 100), 100),
                    "cursor": cursor,
                },
            )
            reviews = (data or {}).get("reviews") or []
            if not reviews:
                return

            for r in reviews:
                yield SteamReview(
                    review_id=str(r.get("recommendationid")),
                    language=r.get("language"),
                    body=r.get("review") or "",
                    voted_up=bool(r.get("voted_up")),
                    votes_helpful=int(r.get("votes_up") or 0),
                    playtime_minutes=(r.get("author") or {}).get("playtime_forever"),
                    created_at=datetime.fromtimestamp(
                        r.get("timestamp_created", 0), tz=UTC
                    ),
                )
                fetched += 1
                if fetched >= max_reviews:
                    return

            next_cursor = (data or {}).get("cursor")
            # Steam иногда зацикливает курсор — защищаемся.
            if not next_cursor or next_cursor in seen_cursors:
                return
            seen_cursors.add(next_cursor)
            cursor = next_cursor


AI_HEADING = "AI Generated Content Disclosure"
AI_PREAMBLE = "The developers describe how their game uses AI Generated Content like this:"


def _parse_ai_disclosure(soup: BeautifulSoup) -> str | None:
    """Текст раскрытия про генеративный ИИ, если он есть на странице.

    Steam кладёт его обычным блоком описания, без отдельного класса, поэтому
    ищем по заголовку и отрезаем служебную преамбулу.
    """
    node = soup.find(string=lambda s: s and AI_HEADING in s)
    if node is None:
        return None
    block = node.find_parent(["div", "section"])
    if block is None:
        return None

    text = block.get_text(" ", strip=True)
    for marker in (AI_PREAMBLE, AI_HEADING):
        if marker in text:
            text = text.split(marker, 1)[1].strip()
    return text[:2000] or None


def _parse_release_date(raw: str | None) -> date | None:
    if not raw:
        return None
    raw = raw.strip()
    for fmt in ("%d %b, %Y", "%b %d, %Y", "%d %B, %Y", "%B %d, %Y", "%b %Y", "%Y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None
