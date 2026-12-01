"""FastAPI triage assistant service with strict JSON output guarding and MongoDB logging."""

from __future__ import annotations

import hmac
import json
import logging
import time
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import ValidationError

from .config import Settings, get_settings
from .mongo import TriageLogRepository
from .prompts import (
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    build_user_prompt,
    detect_prompt_injection,
    sanitize_suggested_reply,
)
from .providers import build_provider
from .providers.fake import detect_languages
from .schemas import LLMTriageOutput, TokenUsage, TriageRequest, TriageResponse

logging.basicConfig(level=logging.INFO, format="%(asctime)s [assistant] %(levelname)s %(message)s")
logger = logging.getLogger("assistant")

app = FastAPI(title="Move Money / Transfer — Refund Triage Assistant", version="1.0.0")

_repo: Optional[TriageLogRepository] = None


def get_repo(settings: Settings = Depends(get_settings)) -> TriageLogRepository:
    global _repo
    if _repo is None:
        _repo = TriageLogRepository(settings)
    return _repo


def verify_service_token(
    x_service_token: Optional[str] = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> None:
    if not x_service_token or not hmac.compare_digest(x_service_token, settings.service_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized: missing or invalid internal service token.",
        )


def _strip_markdown_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 3 and lines[-1].strip() == "```":
            return "\n".join(lines[1:-1]).strip()
    return stripped


@app.get("/health")
async def health(
    settings: Settings = Depends(get_settings),
    repo: TriageLogRepository = Depends(get_repo),
) -> dict[str, object]:
    return {
        "status": "ok",
        "service": "assistant",
        "provider": settings.llm_provider,
        "model": settings.llm_model,
        "prompt_version": PROMPT_VERSION,
        "mongo_connected": repo.ping(),
    }


@app.post(
    "/triage",
    response_model=TriageResponse,
    dependencies=[Depends(verify_service_token)],
)
async def triage_message(
    payload: TriageRequest,
    x_simulate_broken_json: Optional[str] = Header(default=None),
    settings: Settings = Depends(get_settings),
    repo: TriageLogRepository = Depends(get_repo),
) -> TriageResponse:
    """Extract a guarded, strictly validated refund suggestion and log the full run in MongoDB."""
    started = time.perf_counter()
    provider = build_provider(settings)
    user_prompt = build_user_prompt(payload.customer_message)
    detected_languages = detect_languages(payload.customer_message)
    input_injection_warnings = detect_prompt_injection(payload.customer_message)

    simulate_broken = settings.simulate_broken_json or (
        (x_simulate_broken_json or "").strip().lower() in {"1", "true", "yes"}
    )

    if simulate_broken:
        raw_text = "{not valid json: order_number => 1001, broken output"
        provider_name = provider.name
        model_name = settings.llm_model
        usage = TokenUsage(prompt_tokens=42, completion_tokens=15, total_tokens=57)
    else:
        try:
            result = await provider.generate_triage_json(
                system_prompt=SYSTEM_PROMPT,
                user_prompt=user_prompt,
                raw_message=payload.customer_message,
            )
        except Exception as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            repo.record_run(
                {
                    "request_id": payload.request_id,
                    "prompt_version": PROMPT_VERSION,
                    "provider": provider.name,
                    "model": settings.llm_model,
                    "raw_customer_message": payload.customer_message,
                    "raw_model_output": None,
                    "parsed_output": None,
                    "parse_success": False,
                    "error": f"Provider call failed: {exc}",
                    "token_usage": TokenUsage().model_dump(),
                    "latency_ms": latency_ms,
                }
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="LLM provider call failed; request should fall back to manual handling.",
            ) from exc

        raw_text = result.raw_text
        provider_name = result.provider
        model_name = result.model
        usage = TokenUsage(
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            total_tokens=result.total_tokens,
        )

    latency_ms = int((time.perf_counter() - started) * 1000)

    # Strict JSON parsing & Pydantic schema validation
    try:
        cleaned = _strip_markdown_fences(raw_text)
        decoded = json.loads(cleaned)
        if not isinstance(decoded, dict):
            raise ValueError("Model JSON root must be an object.")
        parsed = LLMTriageOutput.model_validate(decoded)
    except (json.JSONDecodeError, ValidationError, ValueError) as exc:
        logger.warning("Model returned invalid JSON for request_id=%s: %s", payload.request_id, exc)
        repo.record_run(
            {
                "request_id": payload.request_id,
                "prompt_version": PROMPT_VERSION,
                "provider": provider_name,
                "model": model_name,
                "raw_customer_message": payload.customer_message,
                "raw_model_output": raw_text,
                "parsed_output": None,
                "parse_success": False,
                "error": str(exc),
                "token_usage": usage.model_dump(),
                "latency_ms": latency_ms,
            }
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Assistant model returned invalid JSON; queued for manual handling.",
        ) from exc

    # Post-parse prompt injection guardrails
    injection_detected = parsed.prompt_injection_detected or bool(input_injection_warnings)
    safe_reply, reply_warnings = sanitize_suggested_reply(
        parsed.suggested_reply, injection_detected
    )
    all_warnings = [*input_injection_warnings, *reply_warnings]

    final_parsed = {
        "order_number": parsed.order_number,
        "amount": parsed.amount,
        "reason_category": parsed.reason_category,
        "urgency": parsed.urgency,
        "suggested_reply": safe_reply,
        "prompt_injection_detected": injection_detected,
    }

    log_id = repo.record_run(
        {
            "request_id": payload.request_id,
            "prompt_version": PROMPT_VERSION,
            "provider": provider_name,
            "model": model_name,
            "raw_customer_message": payload.customer_message,
            "raw_model_output": raw_text,
            "parsed_output": final_parsed,
            "parse_success": True,
            "prompt_injection_detected": injection_detected,
            "guardrail_warnings": all_warnings,
            "detected_languages": detected_languages,
            "token_usage": usage.model_dump(),
            "latency_ms": latency_ms,
        }
    )

    return TriageResponse(
        order_number=parsed.order_number,
        amount=parsed.amount,
        reason_category=parsed.reason_category,
        urgency=parsed.urgency,
        suggested_reply=safe_reply,
        prompt_injection_detected=injection_detected,
        guardrail_warnings=all_warnings,
        detected_languages=detected_languages,
        prompt_version=PROMPT_VERSION,
        provider=provider_name,
        model=model_name,
        token_usage=usage,
        latency_ms=latency_ms,
        log_id=log_id,
    )


@app.get("/logs", dependencies=[Depends(verify_service_token)])
async def recent_logs(
    limit: int = 25,
    repo: TriageLogRepository = Depends(get_repo),
) -> dict[str, object]:
    return {"items": repo.list_recent(limit=min(max(limit, 1), 100))}
