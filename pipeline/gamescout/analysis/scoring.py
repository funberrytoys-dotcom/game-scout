"""Сборка итоговых баллов.

Все входы — уже нормированные 0..1 компоненты (см. signals.percentile_ranks).
Здесь только взвешивание и перевод в 0..100.
"""

from __future__ import annotations

from collections.abc import Mapping

from .signals import clamp


def _weighted(
    components: Mapping[str, float | None],
    weights: Mapping[str, float],
    *,
    renormalize_on_missing: bool = True,
    min_coverage: float = 0.0,
) -> float | None:
    """Взвешенная сумма с честной перенормировкой.

    Если компонента отсутствует (контур выключен, данных не хватило), её вес
    распределяется между остальными пропорционально. Подставлять ноль вместо
    отсутствующих данных нельзя — это молча занижает балл и делает
    выключённый контур штрафом.
    """
    present = {
        k: (components[k], weights[k])
        for k in weights
        if components.get(k) is not None
    }
    if not present:
        return None

    total_weight = sum(w for _, w in present.values())
    if total_weight <= 0:
        return None
    if not renormalize_on_missing and total_weight < 0.999:
        # строгий режим: без всех компонент балл не считаем
        return None

    # Пол покрытия. Перенормировка честна, пока присутствует существенная
    # доля веса. Когда из четырёх компонент осталась одна, балл перестаёт
    # быть сравнимым с баллом, посчитанным по всем четырём: в общем списке
    # наверх выходит не лучшая игра, а та, про которую мы меньше всего знаем.
    # Замеряно на выдаче 19.08.2026: у игр с одной посчитанной компонентой
    # медиана балла 81 против 57 у посчитанных по трём.
    declared = sum(weights.values())
    if min_coverage > 0 and declared > 0 and total_weight / declared < min_coverage:
        return None

    return sum(v * w for v, w in present.values()) / total_weight


def blend(
    components: Mapping[str, float | None],
    weights: Mapping[str, float],
    *,
    min_coverage: float = 0.0,
) -> float | None:
    """Взвешенная сумма с перенормировкой — публичная обёртка над _weighted.

    Нужна другим модулям: правило «отсутствующая компонента перераспределяет
    вес, а не обнуляет балл» должно быть одно на весь проект.
    """
    return _weighted(components, weights, min_coverage=min_coverage)


def trend_score(
    *,
    steam: float | None,
    reddit: float | None,
    google: float | None,
    config: Mapping[str, object],
) -> float | None:
    """TrendScore 0..100 — «насколько это растёт»."""
    weights = dict(config.get("weights", {}))  # type: ignore[arg-type]
    value = _weighted(
        {"steam": steam, "reddit": reddit, "google": google},
        weights,
        renormalize_on_missing=bool(config.get("renormalize_on_missing", True)),
    )
    return None if value is None else round(clamp(value) * 100, 2)


def opportunity_score(
    *,
    trend: float | None,
    demand: float | None,
    buildability: float | None,
    headroom: float | None,
    differentiation: float | None,
    config: Mapping[str, object],
) -> float | None:
    """OpportunityScore 0..100.

    Пять ортогональных компонент. Никакая величина не входит дважды:
      trend           — динамика роста;
      demand          — неудовлетворённый спрос (считается по постам
                        с demand-паттернами и по complaints/feature requests
                        из отзывов, то есть по другим строкам, чем trend);
      buildability    — сложность производства;
      headroom        — свобода ниши;
      differentiation — потенциал переосмысления.
    """
    weights = dict(config.get("weights", {}))  # type: ignore[arg-type]
    value = _weighted(
        {
            "trend": None if trend is None else trend / 100,
            "demand": demand,
            "buildability": buildability,
            "headroom": headroom,
            "differentiation": differentiation,
        },
        weights,
    )
    return None if value is None else round(clamp(value) * 100, 2)


def buildability_to_unit(buildability_1_10: int | None) -> float | None:
    """Шкала Clone Hunter (1..10, где 10 = прототип за 1–2 дня) в 0..1."""
    if buildability_1_10 is None:
        return None
    return clamp((buildability_1_10 - 1) / 9)


def explain(components: Mapping[str, float | None], weights: Mapping[str, float]) -> str:
    """Человекочитаемая раскладка балла — идёт в reasoning возможности.

    Нужна, чтобы через месяц можно было понять, почему что-то попало в радар,
    а не смотреть на голое число.
    """
    parts = []
    for key, weight in sorted(weights.items(), key=lambda kv: -kv[1]):
        value = components.get(key)
        if value is None:
            parts.append(f"{key}: нет данных")
        else:
            parts.append(f"{key}: {value:.2f} × {weight:.0%}")
    return "; ".join(parts)
