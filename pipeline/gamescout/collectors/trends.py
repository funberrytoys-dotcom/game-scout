"""Google Trends — контур по умолчанию ВЫКЛЮЧЕН.

Почему.

1. Официального публичного API нет. Google Trends API объявлен в июле 2025
   и на момент написания остаётся в alpha по заявкам; многие заявки просто
   не получают ответа.
   https://developers.google.com/search/blog/2025/07/trends-api
2. pytrends в 2026 практически не работает — Google отдаёт 429.
3. Даже при рабочем доступе данные ОТНОСИТЕЛЬНЫЕ: 0..100 внутри окна
   запроса. Сравнивать величины между разными запросами и окнами нельзя,
   а именно это неявно предполагала формула interest_change_7d.
   https://support.google.com/trends/answer/4365533
4. Для нишевых запросов вроде «bug collecting game» объём слишком мал —
   данные квантуются в шум.

Вывод: не строй на этом контуре 25% итогового балла, пока не проверишь,
что данные вообще приходят. В scoring.yaml включена перенормировка весов,
поэтому с выключенным контуром система считается корректно.

Три рабочих варианта, если контур всё же нужен:
  A. Платный посредник (SerpAPI / DataForSEO) — стабильно, ~$50+/мес.
  B. Официальный alpha API — подать заявку, ждать.
  C. Wikipedia Pageviews API — бесплатно, официально, честные абсолютные
     числа. Не то же самое, что поисковый спрос, но для проверки «интерес
     выходит за пределы игрового комьюнити» работает не хуже, а иногда
     лучше. Рекомендуемая замена на MVP.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta

import requests

log = logging.getLogger(__name__)

WIKI_API = (
    "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/"
    "en.wikipedia/all-access/user/{article}/daily/{start}/{end}"
)


@dataclass
class TrendPoint:
    keyword: str
    day: date
    interest: float
    window_span: str   # колонка в БД называется так: `window` зарезервировано
    source: str


def fetch_wikipedia_pageviews(
    article: str, *, days: int = 120, user_agent: str = "game-scout/0.1"
) -> list[TrendPoint]:
    """Вариант C — бесплатная и официальная замена Google Trends.

    Отдаёт абсолютные просмотры в день, поэтому, в отличие от Trends,
    величины сопоставимы между темами и между окнами.
    """
    end = date.today()
    start = end - timedelta(days=days)
    url = WIKI_API.format(
        article=article.replace(" ", "_"),
        start=start.strftime("%Y%m%d"),
        end=end.strftime("%Y%m%d"),
    )
    resp = requests.get(url, headers={"User-Agent": user_agent}, timeout=20)
    if resp.status_code == 404:
        return []
    resp.raise_for_status()

    out: list[TrendPoint] = []
    for item in resp.json().get("items", []):
        stamp = item.get("timestamp", "")[:8]
        out.append(
            TrendPoint(
                keyword=article,
                day=date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:8])),
                interest=float(item.get("views", 0)),
                window_span="daily",
                source="wikipedia",
            )
        )
    return out


def fetch_google_trends(keywords: list[str], window_span: str = "30d") -> list[TrendPoint]:
    """Вариант A/B. Реализовать после того, как появится рабочий доступ.

    Если пойдёшь через посредника — не забудь, что значения всё равно
    относительные внутри запроса. Чтобы сравнивать разные ключи между собой,
    их нужно запрашивать ОДНИМ запросом (до 5 в группе) либо привязывать
    к общему опорному слову-якорю, присутствующему в каждой группе.
    """
    raise NotImplementedError(
        "Google Trends отключён. См. docstring модуля и stages.trends в settings.yaml"
    )
