"""Общая обвязка над Anthropic API.

Структурированный вывод получаем через tool use с обязательной схемой —
это надёжнее, чем просить «верни JSON» и потом чинить парсер.
Плюс учёт стоимости: LLM-стадии обязаны укладываться в дневной бюджет.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anthropic

from ..config import env, load_config

log = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

# Цены за миллион токенов (вход, выход). Проверено 18.08.2026.
#
# Модель, которой здесь нет, считается по (3, 15) — то есть бюджет молча
# врёт. Поэтому строки добавляются ДО смены модели в settings.yaml,
# а не после.
PRICING: dict[str, tuple[float, float]] = {
    "claude-haiku-4-5": (1.00, 5.00),
    "claude-sonnet-4-5": (3.00, 15.00),
    "claude-opus-4-5": (5.00, 25.00),
    # Текущее поколение.
    "claude-sonnet-5": (3.00, 15.00),   # до 31.08.2026 действует вводная 2/10
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
    "claude-fable-5": (10.00, 50.00),
}


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Budget:
    max_usd: float
    hard_stop: bool = True
    spent_usd: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0
    by_agent: dict[str, float] = field(default_factory=dict)

    def charge(self, model: str, agent: str, in_tok: int, out_tok: int) -> None:
        in_price, out_price = PRICING.get(model, (3.0, 15.0))
        cost = in_tok / 1e6 * in_price + out_tok / 1e6 * out_price
        self.spent_usd += cost
        self.input_tokens += in_tok
        self.output_tokens += out_tok
        self.calls += 1
        self.by_agent[agent] = self.by_agent.get(agent, 0.0) + cost

    def check(self) -> None:
        if self.hard_stop and self.spent_usd >= self.max_usd:
            raise BudgetExceeded(
                f"дневной бюджет LLM исчерпан: ${self.spent_usd:.2f} / ${self.max_usd:.2f}"
            )

    @property
    def remaining(self) -> float:
        return max(0.0, self.max_usd - self.spent_usd)


def load_prompt(name: str) -> str:
    path = PROMPTS_DIR / name
    if not path.exists():
        raise FileNotFoundError(f"нет промпта {path}")
    return path.read_text(encoding="utf-8")


class LLM:
    def __init__(self, budget: Budget | None = None) -> None:
        cfg = load_config().settings.get("llm", {})
        self.cfg = cfg
        self.client = anthropic.Anthropic(api_key=env("ANTHROPIC_API_KEY"))
        self.budget = budget or Budget(
            max_usd=float(cfg.get("max_daily_cost_usd", 5.0)),
            hard_stop=bool(cfg.get("hard_stop_on_budget", True)),
        )

    @property
    def classifier_model(self) -> str:
        return self.cfg.get("classifier_model", "claude-haiku-4-5")

    @property
    def analyst_model(self) -> str:
        return self.cfg.get("analyst_model", "claude-sonnet-4-5")

    def structured(
        self,
        *,
        model: str,
        system: str,
        user: str,
        schema: dict[str, Any],
        tool_name: str = "emit",
        agent: str = "unknown",
        max_tokens: int = 4096,
    ) -> dict[str, Any]:
        """Один вызов с гарантированной структурой ответа."""
        self.budget.check()

        response = self.client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            tools=[
                {
                    "name": tool_name,
                    "description": "Верни результат анализа строго по схеме.",
                    "input_schema": schema,
                }
            ],
            tool_choice={"type": "tool", "name": tool_name},
            messages=[{"role": "user", "content": user}],
        )

        self.budget.charge(
            model, agent, response.usage.input_tokens, response.usage.output_tokens
        )

        for block in response.content:
            if block.type == "tool_use":
                return dict(block.input)

        raise RuntimeError(f"{agent}: модель не вернула tool_use")

    def batch_structured(
        self, items: list[dict[str, Any]], **kwargs: Any
    ) -> list[dict[str, Any] | None]:
        """Последовательный прогон с мягкой обработкой ошибок.

        Один сбойный элемент не должен ронять весь ночной прогон.
        """
        out: list[dict[str, Any] | None] = []
        for item in items:
            try:
                out.append(self.structured(user=json.dumps(item, ensure_ascii=False), **kwargs))
            except BudgetExceeded:
                log.warning("бюджет исчерпан, остаток пропущен")
                out.extend([None] * (len(items) - len(out)))
                return out
            except Exception as exc:
                log.exception("ошибка LLM на элементе: %s", exc)
                out.append(None)
        return out
