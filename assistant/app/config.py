"""Configuration for the Refund Desk assistant service."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    mongo_uri: str
    mongo_db: str
    llm_provider: str
    llm_model: str
    openai_api_key: str
    openai_base_url: str
    gemini_api_key: str
    service_token: str
    simulate_broken_json: bool


def get_settings() -> Settings:
    return Settings(
        mongo_uri=os.getenv("MONGO_URI", "mongodb://mongo:27017"),
        mongo_db=os.getenv("MONGO_DB", "refund_assistant"),
        llm_provider=os.getenv("LLM_PROVIDER", "fake").strip().lower(),
        llm_model=os.getenv("LLM_MODEL", "fake-multilingual-v1").strip(),
        openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
        openai_base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").strip(),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        service_token=os.getenv(
            "ASSISTANT_SERVICE_TOKEN", "dev-assistant-service-token-change-me"
        ),
        simulate_broken_json=os.getenv("SIMULATE_BROKEN_JSON", "false").strip().lower()
        in {"1", "true", "yes"},
    )
