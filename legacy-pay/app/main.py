"""Mock of an unpleasant, slow, flaky legacy REST payment provider.

Behavior:
- Answers in 1 to 4 seconds (configurable via env vars).
- Fails ~1 in 5 calls with 503 BEFORE paying.
- Sometimes (~15%) pays the refund in its ledger and then stalls/drops the response.
- Strictly idempotent per `idempotency_key` so retries never pay twice.
- Protected by `X-Service-Token` so only `core` can invoke it.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import os
import random
from decimal import Decimal, InvalidOperation
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, Field, field_validator

from .store import PayoutLedger

logging.basicConfig(level=logging.INFO, format="%(asctime)s [legacy-pay] %(levelname)s %(message)s")
logger = logging.getLogger("legacy-pay")

app = FastAPI(title="legacy-pay Mock Payment Provider", version="1.0.0")
ledger = PayoutLedger()


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def verify_service_token(x_service_token: Optional[str] = Header(default=None)) -> None:
    expected = os.getenv("LEGACY_PAY_SERVICE_TOKEN", "dev-legacy-pay-service-token-change-me")
    if not x_service_token or not hmac.compare_digest(x_service_token, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized: only the core service may call legacy-pay.",
        )


class RefundPayoutRequest(BaseModel):
    idempotency_key: str = Field(..., min_length=3, max_length=128)
    order_number: str = Field(..., min_length=1, max_length=64)
    amount: str = Field(..., description="Exact decimal string, e.g. '33.33'")
    currency: str = Field(default="EGP", min_length=3, max_length=3)

    @field_validator("amount", mode="before")
    @classmethod
    def reject_float_and_validate_decimal(cls, v: object) -> str:
        if isinstance(v, float):
            raise ValueError("Float amounts are not allowed; send exact decimal string.")
        try:
            dec = Decimal(str(v))
        except InvalidOperation as exc:
            raise ValueError("Invalid decimal amount.") from exc
        if dec <= Decimal("0.00"):
            raise ValueError("Refund amount must be positive.")
        if dec.as_tuple().exponent < -2:
            raise ValueError("Amount cannot have more than 2 decimal places.")
        return f"{dec.quantize(Decimal('0.01'))}"


class RefundPayoutResponse(BaseModel):
    status: str
    provider_reference: str
    idempotency_key: str
    order_number: str
    amount: str
    currency: str
    paid_at: str
    idempotent_replay: bool


@app.get("/health")
async def health() -> dict[str, object]:
    return {"status": "ok", "service": "legacy-pay", "settled_payouts": ledger.count()}


@app.post(
    "/refunds",
    response_model=RefundPayoutResponse,
    dependencies=[Depends(verify_service_token)],
)
async def create_refund_payout(
    payload: RefundPayoutRequest,
    x_simulate_mode: Optional[str] = Header(default=None),
) -> RefundPayoutResponse:
    """Execute a refund payout with realistic legacy latency, failures, and dropped responses."""
    min_delay = _float_env("LEGACY_PAY_MIN_DELAY_SECONDS", 1.0)
    max_delay = _float_env("LEGACY_PAY_MAX_DELAY_SECONDS", 4.0)
    failure_rate = _float_env("LEGACY_PAY_FAILURE_RATE", 0.20)
    drop_after_pay_rate = _float_env("LEGACY_PAY_DROP_AFTER_PAY_RATE", 0.15)
    drop_delay = _float_env("LEGACY_PAY_DROP_DELAY_SECONDS", 8.0)

    mode = (x_simulate_mode or "").strip().lower()

    # 1. Simulate slow legacy processing time (1-4s by default)
    if mode != "instant" and max_delay > 0:
        delay = random.uniform(min(min_delay, max_delay), max(min_delay, max_delay))
        await asyncio.sleep(delay)

    # 2. Simulate ~1-in-5 transient provider outage BEFORE touching the ledger
    if mode == "fail" or (mode == "" and random.random() < failure_rate):
        logger.warning(
            "Simulated transient failure before payout for idempotency_key=%s",
            payload.idempotency_key,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Legacy payment gateway temporarily unavailable. Safe to retry with same idempotency_key.",
        )

    # 3. Record payout atomically in ledger (idempotent by idempotency_key)
    record = ledger.record_or_get(
        idempotency_key=payload.idempotency_key,
        order_number=payload.order_number,
        amount=Decimal(payload.amount),
        currency=payload.currency,
    )

    # 4. Simulate the nastiest real-world failure: we PAID it, then the response never comes back!
    if mode == "pay_and_timeout" or (
        mode == "" and record.created_new and random.random() < drop_after_pay_rate
    ):
        logger.warning(
            "Simulated PAY-THEN-DROP for idempotency_key=%s ref=%s (sleeping %.1fs)",
            record.idempotency_key,
            record.provider_reference,
            drop_delay,
        )
        await asyncio.sleep(drop_delay)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Upstream bank response lost after settlement.",
        )

    logger.info(
        "Payout %s for idempotency_key=%s order=%s amount=%s %s ref=%s",
        "replayed" if not record.created_new else "settled",
        record.idempotency_key,
        record.order_number,
        record.amount,
        record.currency,
        record.provider_reference,
    )
    return RefundPayoutResponse(
        status="paid",
        provider_reference=record.provider_reference,
        idempotency_key=record.idempotency_key,
        order_number=record.order_number,
        amount=record.amount,
        currency=record.currency,
        paid_at=record.paid_at,
        idempotent_replay=not record.created_new,
    )


@app.get(
    "/refunds/{idempotency_key}",
    response_model=RefundPayoutResponse,
    dependencies=[Depends(verify_service_token)],
)
async def lookup_refund_payout(idempotency_key: str) -> RefundPayoutResponse:
    """Read-only lookup used by core reconciliation when a payout outcome is uncertain."""
    record = ledger.get(idempotency_key)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No settled payout found for this idempotency key.",
        )
    return RefundPayoutResponse(
        status="paid",
        provider_reference=record.provider_reference,
        idempotency_key=record.idempotency_key,
        order_number=record.order_number,
        amount=record.amount,
        currency=record.currency,
        paid_at=record.paid_at,
        idempotent_replay=True,
    )
