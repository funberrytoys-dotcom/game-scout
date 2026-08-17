"""Clone Hunter.

Задача — не копировать игру, а вытащить успешный геймплейный паттерн,
снять с него оболочку и предложить оригинальные концепции на том же ядре.

Запускается только на TOP-N аномалиях Steam (limits.clone_hunter_top_n),
иначе токены уходят на игры, которые системе не интересны.

Про якоря: без калибровочных примеров LLM ставит «2–4 дня» вообще всему.
Якоря из scoring.yaml подставляются в промпт как few-shot и заметно
выправляют оценку. Их надо заполнить руками по играм, которые ты сам
разбирал, — это единственный способ привязать шкалу к своей реальной
скорости, а не к средней по интернету.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from ..config import load_config
from .llm import LLM, load_prompt

log = logging.getLogger(__name__)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "core_loop": {"type": "string", "description": "3-5 шагов через →"},
        "meta_loop": {"type": "string"},
        "progression": {"type": "string"},
        "retention_mechanics": {"type": "string"},
        "monetization": {"type": "string"},
        "gameplay_complexity": {"type": "integer", "minimum": 1, "maximum": 10},
        "graphics_complexity": {"type": "integer", "minimum": 1, "maximum": 10},
        "animation_complexity": {"type": "integer", "minimum": 1, "maximum": 10},
        "backend_complexity": {"type": "integer", "minimum": 1, "maximum": 10},
        "content_complexity": {"type": "integer", "minimum": 1, "maximum": 10},
        "prototype_days_min": {"type": "integer", "minimum": 1},
        "prototype_days_max": {"type": "integer", "minimum": 1},
        "buildability": {
            "type": "integer",
            "minimum": 1,
            "maximum": 10,
            "description": "10 = прототип за 1-2 дня, 5 = 2-4 недели, 1 = не для нас",
        },
        "why_commercial": {"type": "string"},
        "abstract_pattern": {
            "type": "string",
            "description": "Паттерн БЕЗ темы и персонажей, например 'collect → upgrade → automate'",
        },
        "differentiation": {
            "type": "number",
            "minimum": 0,
            "maximum": 1,
            "description": "Насколько легко сделать заметно иначе, не потеряв ядро",
        },
        "disqualified": {
            "type": "boolean",
            "description": "true, если игра из запрещённых категорий (AAA, MMO, сложный мультиплеер, большие открытые миры, контентные RPG)",
        },
        "disqualified_reason": {"type": "string"},
        "concepts": {
            "type": "array",
            "minItems": 3,
            "maxItems": 5,
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "pitch": {"type": "string", "description": "1-2 предложения"},
                    "theme_slug": {"type": "string"},
                    "why_different": {"type": "string"},
                    "prototype_days": {"type": "string"},
                },
                "required": ["title", "pitch", "why_different", "prototype_days"],
            },
        },
    },
    "required": [
        "core_loop", "abstract_pattern", "gameplay_complexity", "graphics_complexity",
        "animation_complexity", "backend_complexity", "content_complexity",
        "prototype_days_min", "prototype_days_max", "buildability",
        "why_commercial", "differentiation", "disqualified", "concepts",
    ],
}


class CloneHunter:
    def __init__(self, llm: LLM | None = None) -> None:
        self.llm = llm or LLM()
        cfg = load_config()
        anchors = cfg.scoring.get("buildability_anchors", [])
        self.system = load_prompt("clone_hunter.md").replace(
            "{{ANCHORS}}", _format_anchors(anchors)
        )

    def analyse(
        self,
        *,
        name: str,
        description: str,
        tags: list[str],
        price_cents: int | None,
        reviews_total: int | None,
        positive_percent: float | None,
        velocity_7d: float | None,
        review_insights: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload = {
            "name": name,
            "description": (description or "")[:2000],
            "steam_tags": tags[:25],
            "price_usd": round(price_cents / 100, 2) if price_cents else 0,
            "reviews_total": reviews_total,
            "positive_percent": positive_percent,
            "reviews_per_day": round(velocity_7d, 1) if velocity_7d else None,
            "what_players_say": review_insights or {},
        }
        return self.llm.structured(
            model=self.llm.analyst_model,
            system=self.system,
            user=json.dumps(payload, ensure_ascii=False),
            schema=SCHEMA,
            tool_name="clone_report",
            agent="clone_hunter",
            max_tokens=4096,
        )


def _format_anchors(anchors: list[dict[str, Any]]) -> str:
    if not anchors:
        return "(якоря не заданы — оценки будут систематически оптимистичны)"
    lines = []
    for a in anchors:
        lines.append(
            f"- {a.get('game')} — паттерн «{a.get('pattern')}»: "
            f"buildability {a.get('buildability')}/10, прототип {a.get('prototype_days')} дней. "
            f"Почему: {a.get('why')}"
        )
    return "\n".join(lines)
