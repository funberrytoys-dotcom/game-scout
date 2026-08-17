"""Классификация в ЗАКРЫТУЮ таксономию.

Самая важная стадия пайплайна и одновременно самая недооценённая в исходном
ТЗ, где она была одной строкой («06. Extract mechanics»).

Если разрешить модели придумывать теги свободно, «bug collecting»,
«insect collection» и «collecting bugs» станут тремя разными сущностями.
Сигнал размажется по ним, ни один не наберёт значимого объёма, кросс-сигнал
не сойдётся никогда — и система будет молча выдавать пустоту, выглядя при
этом рабочей. Поэтому модель обязана выбирать slug из перечня, а при
отсутствии подходящего — вернуть `unclassified` и предложение в справочник.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Sequence
from typing import Any

from ..config import load_config
from .llm import LLM, load_prompt

log = logging.getLogger(__name__)


def _schema(mech: Sequence[str], themes: Sequence[str], styles: Sequence[str],
            shapes: Sequence[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "mechanics": {
                "type": "array",
                "maxItems": 3,
                "items": {
                    "type": "object",
                    "properties": {
                        "slug": {"type": "string", "enum": list(mech)},
                        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    },
                    "required": ["slug", "confidence"],
                },
            },
            "themes": {
                "type": "array",
                "maxItems": 3,
                "items": {
                    "type": "object",
                    "properties": {
                        "slug": {"type": "string", "enum": list(themes)},
                        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    },
                    "required": ["slug", "confidence"],
                },
            },
            "visual_style": {"type": "string", "enum": list(styles) + ["unknown"]},
            "session_shape": {"type": "string", "enum": list(shapes) + ["unknown"]},
            "taxonomy_gap": {
                "type": "string",
                "description": (
                    "Если ни один slug не подошёл — краткое предложение, "
                    "какую запись стоит добавить в справочник. Иначе пустая строка."
                ),
            },
        },
        "required": ["mechanics", "themes", "visual_style", "session_shape", "taxonomy_gap"],
    }


class Classifier:
    def __init__(self, llm: LLM | None = None) -> None:
        self.llm = llm or LLM()
        tax = load_config().taxonomy
        self.mechanics = [m["slug"] for m in tax.get("mechanics", [])]
        self.themes = [t["slug"] for t in tax.get("themes", [])]
        self.styles = [s["slug"] for s in tax.get("visual_styles", [])]
        self.shapes = [s["slug"] for s in tax.get("session_shapes", [])]
        self.schema = _schema(self.mechanics, self.themes, self.styles, self.shapes)
        self.system = load_prompt("classifier.md").replace(
            "{{TAXONOMY}}", self._taxonomy_block(tax)
        )

    @staticmethod
    def _taxonomy_block(tax: dict[str, Any]) -> str:
        lines: list[str] = []
        for section in ("mechanics", "themes", "visual_styles", "session_shapes"):
            lines.append(f"\n## {section}")
            for item in tax.get(section, []):
                aliases = ", ".join(item.get("aliases", [])[:6])
                suffix = f"  (также: {aliases})" if aliases else ""
                lines.append(f"- {item['slug']} — {item['label']}{suffix}")
        return "\n".join(lines)

    def classify_game(self, *, name: str, description: str, tags: Iterable[str]) -> dict[str, Any]:
        payload = {
            "kind": "steam_game",
            "name": name,
            "description": (description or "")[:1500],
            "steam_tags": list(tags)[:20],
        }
        return self.llm.structured(
            model=self.llm.classifier_model,
            system=self.system,
            user=json.dumps(payload, ensure_ascii=False),
            schema=self.schema,
            tool_name="classify",
            agent="classifier",
            max_tokens=1024,
        )

    def classify_post(self, *, title: str, body: str, subreddit: str) -> dict[str, Any]:
        payload = {
            "kind": "reddit_post",
            "subreddit": subreddit,
            "title": title,
            "body": (body or "")[:1500],
        }
        return self.llm.structured(
            model=self.llm.classifier_model,
            system=self.system,
            user=json.dumps(payload, ensure_ascii=False),
            schema=self.schema,
            tool_name="classify",
            agent="classifier",
            max_tokens=1024,
        )


def collect_taxonomy_gaps(results: Iterable[dict[str, Any]]) -> list[str]:
    """Кандидаты в справочник — отчёт для ручного ревью.

    Таксономия должна расти, но только через твоё решение и миграцию,
    иначе закрытость справочника теряет смысл.
    """
    gaps = [r.get("taxonomy_gap", "").strip() for r in results if r]
    return sorted({g for g in gaps if g})
