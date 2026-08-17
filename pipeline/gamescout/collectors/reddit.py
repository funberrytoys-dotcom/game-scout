"""Reddit collector.

Принципиальное решение: НЕ пользуемся поиском Reddit. Он релевантностный,
неполный и молча пропускает посты — считать по нему динамику упоминаний
нельзя. Вместо этого тянем /new у каждого сабреддита и индексируем локально;
подсчёт упоминаний делается уже по своей базе.

Pushshift публично мёртв, поэтому глубже листания /new (примерно 1000 постов
на сабреддит) истории не достать. Для мелких сабреддитов это недели, для
крупных — дни. На первом запуске стоит выбрать максимум.

Аутентификация: OAuth client_credentials для script app. Free tier —
100 запросов в минуту, для суточного сбора хватает с большим запасом.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime

import requests

from ..config import env, load_config

log = logging.getLogger(__name__)

TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
API = "https://oauth.reddit.com"


@dataclass
class RedditPost:
    post_id: str
    subreddit: str
    title: str
    body: str
    author: str | None
    score: int
    num_comments: int
    permalink: str
    created_at: datetime
    is_demand: bool = False
    demand_phrase: str | None = None


class RedditClient:
    def __init__(self) -> None:
        cfg = load_config().reddit
        self.cfg = cfg
        auth = cfg.get("auth", {})
        self.user_agent = auth.get("user_agent", "game-scout/0.1")
        self._client_id = env(auth.get("client_id_env", "REDDIT_CLIENT_ID"))
        self._client_secret = env(auth.get("client_secret_env", "REDDIT_CLIENT_SECRET"))
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": self.user_agent})
        self._token: str | None = None
        self._token_expires = 0.0
        self._patterns = _compile_patterns(cfg.get("demand_patterns", []))

    def _auth_header(self) -> dict[str, str]:
        if self._token and time.time() < self._token_expires - 60:
            return {"Authorization": f"bearer {self._token}"}

        resp = requests.post(
            TOKEN_URL,
            auth=(self._client_id, self._client_secret),
            data={"grant_type": "client_credentials"},
            headers={"User-Agent": self.user_agent},
            timeout=20,
        )
        resp.raise_for_status()
        payload = resp.json()
        self._token = payload["access_token"]
        self._token_expires = time.time() + payload.get("expires_in", 3600)
        return {"Authorization": f"bearer {self._token}"}

    def iter_new(self, subreddit: str, *, limit: int = 500) -> Iterator[RedditPost]:
        """Листает /new с пагинацией по `after`."""
        fetched = 0
        after: str | None = None

        while fetched < limit:
            resp = self.session.get(
                f"{API}/r/{subreddit}/new",
                headers=self._auth_header(),
                params={"limit": min(100, limit - fetched), "after": after},
                timeout=20,
            )
            if resp.status_code == 429:
                wait = int(resp.headers.get("x-ratelimit-reset", 60))
                log.warning("429 от Reddit, пауза %s c", wait)
                time.sleep(wait)
                continue
            resp.raise_for_status()

            data = resp.json().get("data") or {}
            children = data.get("children") or []
            if not children:
                return

            for child in children:
                d = child.get("data") or {}
                if _is_noise(d, self.cfg.get("noise_filters", {})):
                    continue
                post = RedditPost(
                    post_id=d["id"],
                    subreddit=subreddit,
                    title=d.get("title") or "",
                    body=d.get("selftext") or "",
                    author=d.get("author"),
                    score=int(d.get("score") or 0),
                    num_comments=int(d.get("num_comments") or 0),
                    permalink="https://reddit.com" + (d.get("permalink") or ""),
                    created_at=datetime.fromtimestamp(
                        d.get("created_utc", 0), tz=UTC
                    ),
                )
                phrase = detect_demand(f"{post.title}\n{post.body}", self._patterns)
                post.is_demand = phrase is not None
                post.demand_phrase = phrase
                yield post
                fetched += 1

            after = data.get("after")
            if not after:
                return


def _compile_patterns(patterns: list[str]) -> list[re.Pattern[str]]:
    return [re.compile(p, re.IGNORECASE) for p in patterns]


def detect_demand(text: str, patterns: list[re.Pattern[str]]) -> str | None:
    """Ищет формулировку неудовлетворённого спроса.

    Это главная ценность Reddit-контура. Пост «я бы хотел игру, где...»
    стоит дороже сотни постов о том, что популярно: популярное видно и так,
    а несделанное — нет.
    """
    for pattern in patterns:
        match = pattern.search(text)
        if match:
            return match.group(0)[:200]
    return None


def _is_noise(post: dict, filters: dict) -> bool:
    title = post.get("title") or ""
    if len(title) < filters.get("min_title_length", 0):
        return True
    flair = post.get("link_flair_text")
    if flair and flair in (filters.get("drop_flairs") or []):
        return True
    return bool(post.get("stickied"))
