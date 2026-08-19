"""Пригодность игры к повторению в одиночку.

Три ортогональных вопроса, на каждый отвечаем отдельно:

  build    — насколько прост сам паттерн (из build_prior справочника);
  solo_fit — потянет ли это один человек (из тегов Steam);
  trend    — растёт ли оно прямо сейчас (из уже посчитанных сигналов).

Всё считается без модели: build_prior проставлен в taxonomy.yaml руками,
теги приходят со страницы игры. Это оценка по косвенным признакам, и она
не заменяет разбор Clone Hunter — но доступна по всем играм сразу и стоит
ноль. Модель потом уточняет её у тех пятнадцати, что дошли до аномалий.

Ни одна функция здесь не ходит в сеть и в БД.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from .scoring import blend
from .signals import clamp

# Минимальная доля веса, при которой балл ещё сравним с баллом, посчитанным
# по всем компонентам. Ниже — не выставляем ничего.
MIN_COVERAGE = 0.5


def _norm(tags: Iterable[str]) -> set[str]:
    return {str(t).strip().lower() for t in tags if t}


def solo_fit(tags: Iterable[str], config: Mapping[str, object]) -> float | None:
    """0..1: насколько игра в принципе подъёмна одному человеку.

    Считается по тегам, а не по описанию: тег ставят игроки, и «Co-op»
    у них означает именно кооператив, а не слово из маркетингового текста.

    Без тегов — None, а не 0.5. Середина шкалы такое же выдуманное число,
    как ноль: она превращает незнание в утверждение «пригодность средняя»
    и тянет игру в середину списка вместо того, чтобы честно убрать её
    из ранжирования.
    """
    present = _norm(tags)
    if not present:
        return None

    blockers = _norm(config.get("blockers", []))  # type: ignore[arg-type]
    heavy = _norm(config.get("heavy", []))  # type: ignore[arg-type]
    boosters = _norm(config.get("boosters", []))  # type: ignore[arg-type]

    if present & blockers:
        # MMO и большой открытый мир не «сложнее на сколько-то», а просто
        # не про одного разработчика. Мягкий штраф тут врал бы.
        return 0.05

    score = 0.75
    score -= 0.18 * len(present & heavy)
    score += 0.06 * len(present & boosters)
    return round(clamp(score), 4)


def build_from_mechanics(build_priors: Sequence[int | None]) -> float | None:
    """0..1 из build_prior механик игры (1..10, где 10 = прототип за пару дней).

    Берём минимум, а не среднее: сложность игры определяет самая тяжёлая
    её часть. «Merge + процедурная генерация мира» — это не «где-то посередине»,
    это тяжело.
    """
    known = [int(p) for p in build_priors if p is not None]
    if not known:
        return None
    return round(clamp((min(known) - 1) / 9), 4)


def trend_component(
    velocity_pct: float | None, acceleration: float | None
) -> float | None:
    """0..1: перцентиль скорости, приподнятый ускорением.

    Ускорение важнее абсолюта: игра на +30 в день и разгоне интереснее
    игры на +300 в день, которая уже выдыхается.
    """
    if velocity_pct is None:
        return None
    score = float(velocity_pct)
    if acceleration is not None:
        # ±25% ускорения двигают оценку не больше чем на четверть шкалы.
        score += clamp(acceleration, -1.0, 1.0) * 0.25
    return round(clamp(score), 4)


def score_game(
    *,
    tags: Iterable[str],
    build_priors: Sequence[int | None],
    velocity_pct: float | None,
    acceleration: float | None,
    positive_percent: float | None,
    config: Mapping[str, object],
) -> dict[str, float | None]:
    """Итог 0..100 и его составляющие.

    Отсутствующая компонента не обнуляет балл, а перераспределяет вес:
    у игры без тегов «простота» неизвестна, и это не повод считать её
    сложной.
    """
    fit = solo_fit(tags, config)
    build = build_from_mechanics(build_priors)
    trend = trend_component(velocity_pct, acceleration)
    quality = None if positive_percent is None else clamp(float(positive_percent) / 100)

    components: dict[str, float | None] = {
        "build": build,
        "solo_fit": fit,
        "trend": trend,
        "quality": quality,
    }
    # Тренд обязателен. Балл сортирует очередь прототипов по вероятности
    # успеха, а у игры без ряда снимков нет ни одного свидетельства спроса —
    # подтвердить эту вероятность ей нечем. Пустой результат честнее, чем
    # место в топе, полученное за отсутствие данных.
    if trend is None:
        total = None
    else:
        total = blend(
            components,
            dict(config.get("weights", {})),  # type: ignore[arg-type]
            min_coverage=MIN_COVERAGE,
        )

    return {
        "solo_score": None if total is None else round(total * 100, 2),
        "build_score": None if build is None else round(build * 100, 2),
        "solo_fit_score": None if fit is None else round(fit * 100, 2),
        "trend_score": None if trend is None else round(trend * 100, 2),
    }
