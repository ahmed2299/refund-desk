"""Provider factory controlled purely via environment config."""

from __future__ import annotations

from ..config import Settings
from .base import LLMProvider
from .fake import FakeLLMProvider
from .gemini_provider import GeminiProvider
from .openai_provider import OpenAIProvider


def build_provider(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "openai":
        return OpenAIProvider(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            model=settings.llm_model,
        )
    if settings.llm_provider == "gemini":
        return GeminiProvider(
            api_key=settings.gemini_api_key,
            model=settings.llm_model,
        )
    return FakeLLMProvider(model=settings.llm_model or "fake-multilingual-v1")
