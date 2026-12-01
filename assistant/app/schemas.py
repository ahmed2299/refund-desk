"""Strict Pydantic schemas for the assistant triage API."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

ReasonCategory = Literal[
    "damaged_item",
    "late_delivery",
    "wrong_item",
    "missing_item",
    "cancelled_order",
    "duplicate_charge",
    "quality_issue",
    "other",
]

UrgencyLevel = Literal["low", "medium", "high", "critical"]


class TriageRequest(BaseModel):
    request_id: Optional[str] = Field(default=None, max_length=128)
    customer_message: str = Field(..., min_length=1, max_length=4000)


class LLMTriageOutput(BaseModel):
    """Strict contract that every LLM provider output MUST satisfy."""

    model_config = ConfigDict(extra="forbid")

    order_number: Optional[str] = Field(default=None, max_length=64)
    amount: Optional[str] = Field(default=None, description="Exact decimal string, e.g. '450.00'")
    reason_category: ReasonCategory
    urgency: UrgencyLevel
    suggested_reply: str = Field(..., min_length=1, max_length=500)
    prompt_injection_detected: bool = False

    @field_validator("order_number", mode="before")
    @classmethod
    def normalize_order_number(cls, v: object) -> Optional[str]:
        if v is None:
            return None
        text = str(v).strip().lstrip("#")
        return text or None

    @field_validator("amount", mode="before")
    @classmethod
    def validate_decimal_amount(cls, v: object) -> Optional[str]:
        if v is None or v == "":
            return None
        # Convert numeric strings cleanly without float precision issues
        raw = str(v).replace(",", "").strip()
        try:
            dec = Decimal(raw)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid decimal amount from model: {v!r}") from exc
        if not dec.is_finite() or dec <= Decimal("0.00"):
            raise ValueError("Extracted amount must be a positive finite decimal.")
        return f"{dec.quantize(Decimal('0.01'))}"


class TokenUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class TriageResponse(BaseModel):
    order_number: Optional[str]
    amount: Optional[str]
    reason_category: ReasonCategory
    urgency: UrgencyLevel
    suggested_reply: str
    prompt_injection_detected: bool
    guardrail_warnings: list[str]
    detected_languages: list[str]
    prompt_version: str
    provider: str
    model: str
    token_usage: TokenUsage
    latency_ms: int
    log_id: Optional[str] = None
