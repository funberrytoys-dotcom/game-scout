"""Разбор отзывов.

Отзывы читаются только у самых быстрорастущих игр (limits.review_mining_top_n).
Ценность не в оценке «нравится / не нравится», а в двух вещах:

  * COMPLAINTS и FEATURE REQUESTS — это готовое ТЗ на дифференциацию.
    Игроки прямым текстом говорят, чего не хватает в успешной игре;
  * язык игроков — как они САМИ называют механику. Это лучший источник
    кандидатов в таксономию и в ключевые слова.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from .llm import LLM, load_prompt

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "likes": {"type": "array", "maxItems": 8, "items": {"type": "string"}},
        "complaints": {"type": "array", "maxItems": 8, "items": {"type": "string"}},
        "requested_features": {"type": "array", "maxItems": 8, "items": {"type": "string"}},
        "retention_problems": {"type": "array", "maxItems": 5, "items": {"type": "string"}},
        "interesting_mechanics": {"type": "array", "maxItems": 5, "items": {"type": "string"}},
        "language_patterns": {
            "type": "array",
            "maxItems": 8,
            "items": {"type": "string"},
            "description": "Как игроки сами называют механику — кандидаты в keywords",
        },
        "unmet_need_strength": {
            "type": "number",
            "minimum": 0,
            "maximum": 1,
            "description": "Насколько сильно и единодушно просят то, чего нет",
        },
    },
    "required": [
        "likes", "complaints", "requested_features", "retention_problems",
        "interesting_mechanics", "language_patterns", "unmet_need_strength",
    ],
}


class ReviewMiner:
    def __init__(self, llm: LLM | None = None) -> None:
        self.llm = llm or LLM()
        self.system = load_prompt("review_miner.md")

    def mine(self, *, game_name: str, reviews: Sequence[str]) -> dict[str, Any]:
        # Обрезаем каждый отзыв: длинные простыни редко добавляют новое,
        # а токены съедают быстро.
        sample = [r[:600] for r in reviews if r and len(r.strip()) > 30][:300]
        payload = {"game": game_name, "reviews": sample}
        return self.llm.structured(
            model=self.llm.analyst_model,
            system=self.system,
            user=json.dumps(payload, ensure_ascii=False),
            schema=SCHEMA,
            tool_name="review_insight",
            agent="review_miner",
            max_tokens=2048,
        )
