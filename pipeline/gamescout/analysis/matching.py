"""Сопоставление текста с закрытой таксономией по алиасам.

Почему не LLM. Упоминания нужны по ВСЕМ постам: если разметить моделью только
часть, динамика будет считаться по огрызку выборки и «рост» окажется ростом
доли размеченного. При этом прогон трёх тысяч постов через модель каждый день
съедает дневной бюджет целиком. Поле `aliases` в таксономии заведено ровно для
этого — в схеме прямо написано «для матчинга, не для генерации».

Модель остаётся там, где без неё нельзя: посты с формулировкой спроса, где
важно понять, чего человек ХОЧЕТ, а не какие слова он употребил.

Точность важнее полноты. Односложное «merge» встречается в r/gamedev в
значении «мердж веток», поэтому короткие однословные термины не берём:
лучше недосчитать упоминаний, чем годами копить шум в сигнале.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

MIN_SINGLE_WORD_LENGTH = 7

_NON_WORD = re.compile(r"[^a-z0-9]+")


def normalize(text: str) -> str:
    return _NON_WORD.sub(" ", (text or "").lower()).strip()


@dataclass(frozen=True)
class Matcher:
    taxonomy_id: int
    slug: str
    pattern: re.Pattern[str]
    # Термины для поиска в прозе: короткие однословные отброшены.
    terms: tuple[str, ...]
    # Все термины без отсева — для сопоставления с тегами, где двусмысленности
    # нет: тег «Merge» это и есть механика, а не слово из предложения.
    tag_terms: tuple[str, ...] = ()


def _all_terms(row: Mapping[str, object]) -> list[str]:
    """Все написания записи справочника, нормализованные, без отсева."""
    raw: list[str] = []
    label = row.get("label")
    if isinstance(label, str):
        raw.append(label)
    aliases = row.get("aliases") or []
    if isinstance(aliases, Iterable) and not isinstance(aliases, (str, bytes)):
        raw.extend(str(a) for a in aliases)

    out: list[str] = []
    for term in (p for t in raw for p in str(t).split("/")):
        norm = normalize(term)
        if norm and norm not in out:
            out.append(norm)
    return out


def _terms_for(row: Mapping[str, object], min_single_word_length: int) -> list[str]:
    raw: list[str] = []
    label = row.get("label")
    if isinstance(label, str):
        raw.append(label)
    aliases = row.get("aliases") or []
    if isinstance(aliases, Iterable) and not isinstance(aliases, (str, bytes)):
        raw.extend(str(a) for a in aliases)

    # «Bullet heaven / Survivor-like» — это два названия одного и того же,
    # а не один четырёхсловный термин. Без разделения такая метка не
    # совпадёт никогда.
    parts = [p for term in raw for p in str(term).split("/")]

    out: list[str] = []
    for term in parts:
        norm = normalize(term)
        if not norm:
            continue
        words = norm.split(" ")
        if len(words) == 1 and len(norm) < min_single_word_length:
            # «idle», «merge», «cozy» — слишком общие слова, дают ложные
            # срабатывания чаще, чем настоящие упоминания.
            continue
        if norm not in out:
            out.append(norm)
    return out


def build_matchers(
    taxonomy: Sequence[Mapping[str, object]],
    *,
    min_single_word_length: int = MIN_SINGLE_WORD_LENGTH,
) -> list[Matcher]:
    matchers: list[Matcher] = []
    for row in taxonomy:
        every = _all_terms(row)
        if not every:
            continue
        terms = _terms_for(row, min_single_word_length)
        # Запись, у которой все написания короткие и однословные, для прозы
        # непригодна — но для тегов вполне годится.
        alternatives = "|".join(r"\s+".join(t.split(" ")) for t in terms) or r"(?!)"
        matchers.append(
            Matcher(
                taxonomy_id=int(row["id"]),  # type: ignore[arg-type]
                slug=str(row.get("slug") or ""),
                pattern=re.compile(rf"\b(?:{alternatives})\b"),
                terms=tuple(terms),
                tag_terms=tuple(every),
            )
        )
    return matchers


def match_tags(tags: Iterable[str], matchers: Sequence[Matcher]) -> set[int]:
    """Механики по тегам Steam.

    Тег — уже отобранный термин, а не слово из предложения: «Merge» в теге
    это механика слияния, и осторожность, нужная в прозе, здесь только вредит.
    Поэтому сравниваем целиком и точно, включая короткие однословные названия.
    """
    normalized = {normalize(t) for t in tags if t}
    normalized.discard("")
    if not normalized:
        return set()
    return {
        m.taxonomy_id
        for m in matchers
        if normalized & set(m.tag_terms)
    }


def match_text(text: str, matchers: Sequence[Matcher]) -> set[int]:
    norm = normalize(text)
    if not norm:
        return set()
    return {m.taxonomy_id for m in matchers if m.pattern.search(norm)}


def match_posts(
    posts: Sequence[Mapping[str, object]], matchers: Sequence[Matcher]
) -> dict[object, set[int]]:
    """post_id (внутренний, не reddit) -> множество taxonomy_id."""
    out: dict[object, set[int]] = {}
    for post in posts:
        text = f"{post.get('title') or ''}\n{post.get('body') or ''}"
        hit = match_text(text, matchers)
        if hit:
            out[post.get("id")] = hit
    return out
