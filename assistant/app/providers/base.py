"""Abstract provider contract for swappable LLM backends."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderResult:
    raw_text: str
    model: str
    provider: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class LLMProvider(ABC):
    name: str = "base"

    @abstractmethod
    async def generate_triage_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        raw_message: str,
    ) -> ProviderResult:
        """Return raw JSON string produced by the model along with token counts."""
