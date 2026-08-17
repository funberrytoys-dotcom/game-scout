"""Chief Analyst — финальный отбор.

Получает уже посчитанные сигналы и отчёты Clone Hunter. Его работа —
не пересчитывать баллы (это делает код в analysis/), а выбрать и объяснить.

Жёсткие ограничения:
  * максимум 5 возможностей в день;
  * не больше одного PROTOTYPE в неделю — 100+ «возможностей» в месяц
    маленькая команда не переварит, а безлимитный статус PROTOTYPE
    обесценивает сам статус;
  * механику без is_significant в радар не пускать, каким бы красивым
    ни был процент роста.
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
        "opportunities": {
            "type": "array",
            "maxItems": 5,
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "taxonomy_slug": {"type": "string"},
                    "concept": {"type": "string"},
                    "concept_pitch": {"type": "string"},
                    "decision": {
                        "type": "string",
                        "enum": ["ignore", "watch", "research", "prototype"],
                    },
                    "reasoning": {
                        "type": "string",
                        "description": "3-5 предложений, почему это важно ИМЕННО СЕЙЧАС",
                    },
                    "risk": {
                        "type": "string",
                        "description": "Главный риск или причина, по которой это может оказаться шумом",
                    },
                    "source_game_names": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title", "taxonomy_slug", "decision", "reasoning", "risk"],
            },
        },
        "watchlist": {"type": "array", "maxItems": 8, "items": {"type": "string"}},
        "rejected_note": {
            "type": "string",
            "description": "Что выглядело интересным, но было отброшено, и почему",
        },
    },
    "required": ["opportunities", "watchlist", "rejected_note"],
}


class ChiefAnalyst:
    def __init__(self, llm: LLM | None = None) -> None:
        self.llm = llm or LLM()
        cfg = load_config()
        self.limits = cfg.limits
        self.system = (
            load_prompt("chief_analyst.md")
            .replace("{{MAX_OPPORTUNITIES}}", str(self.limits.get("max_opportunities_per_day", 5)))
            .replace(
                "{{MAX_PROTOTYPE_PER_WEEK}}",
                str(self.limits.get("max_prototype_decisions_per_week", 1)),
            )
        )

    def decide(
        self,
        *,
        date_iso: str,
        mechanics: list[dict[str, Any]],
        anomaly_games: list[dict[str, Any]],
        clone_reports: list[dict[str, Any]],
        demand_posts: list[dict[str, Any]],
        prototypes_this_week: int,
    ) -> dict[str, Any]:
        payload = {
            "date": date_iso,
            "prototype_slots_left": max(
                0,
                int(self.limits.get("max_prototype_decisions_per_week", 1))
                - prototypes_this_week,
            ),
            "mechanics": mechanics[:40],
            "fast_growing_games": anomaly_games[:20],
            "clone_reports": clone_reports[:15],
            "player_demand": demand_posts[:40],
        }
        return self.llm.structured(
            model=self.llm.analyst_model,
            system=self.system,
            user=json.dumps(payload, ensure_ascii=False),
            schema=SCHEMA,
            tool_name="daily_radar",
            agent="chief_analyst",
            max_tokens=8192,
        )
