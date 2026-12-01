"""Core domain services: intake, resilient assistant triage, dual-approval, atomic concurrency control, and idempotent payouts."""

from __future__ import annotations

import contextlib
import logging
import threading
import time
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

import httpx
from django.conf import settings
from django.db import close_old_connections, connection, transaction
from django.db.models import F
from django.utils import timezone

from .models import Agent, AuditLog, Order, PayoutAttempt, RefundRequest

logger = logging.getLogger("refunds.services")

# SQLite ignores SELECT ... FOR UPDATE; this process lock only activates on SQLite
# so PostgreSQL relies purely on native row-level locks + atomic CAS UPDATE.
_SQLITE_WRITE_LOCK = threading.Lock()

VALID_REASONS = {choice[0] for choice in RefundRequest.REASON_CHOICES}
VALID_URGENCIES = {choice[0] for choice in RefundRequest.URGENCY_CHOICES}


class DomainValidationError(Exception):
    """Raised when business rules (balance, decimal math, dual approval) are violated."""


class ConflictError(Exception):
    """Raised when a concurrent state transition has already claimed or finalized the refund."""


def parse_exact_decimal(value: Any, *, field_name: str = "amount") -> Decimal:
    """Strictly parse a monetary value as exact Decimal(0.01). Never accepts floats."""
    if isinstance(value, float):
        raise DomainValidationError(
            f"{field_name} must be an exact decimal string (floats are forbidden)."
        )
    if value is None or str(value).strip() == "":
        raise DomainValidationError(f"{field_name} is required.")
    raw = str(value).replace(",", "").strip()
    try:
        dec = Decimal(raw)
    except InvalidOperation as exc:
        raise DomainValidationError(f"Invalid decimal value for {field_name}: {value!r}") from exc
    if not dec.is_finite() or dec <= Decimal("0.00"):
        raise DomainValidationError(f"{field_name} must be greater than 0.00.")
    if dec.as_tuple().exponent < -2:
        raise DomainValidationError(f"{field_name} cannot have more than 2 decimal places.")
    return dec.quantize(Decimal("0.01"))


def _requires_second_approval(amount: Optional[Decimal]) -> bool:
    if amount is None:
        return False
    return amount > settings.DUAL_APPROVAL_THRESHOLD_EGP


def _validate_assistant_payload(data: Any) -> dict[str, Any]:
    """Defensively validate JSON returned by assistant before trusting it as a draft suggestion."""
    if not isinstance(data, dict):
        raise ValueError("Assistant response must be a JSON object.")

    reason = data.get("reason_category")
    urgency = data.get("urgency")
    suggested_reply = data.get("suggested_reply")

    if reason not in VALID_REASONS:
        raise ValueError(f"Invalid reason_category from assistant: {reason!r}")
    if urgency not in VALID_URGENCIES:
        raise ValueError(f"Invalid urgency from assistant: {urgency!r}")
    if not isinstance(suggested_reply, str) or not suggested_reply.strip():
        raise ValueError("Assistant must provide a non-empty suggested_reply.")

    raw_amount = data.get("amount")
    parsed_amount: Optional[Decimal] = None
    if raw_amount is not None and str(raw_amount).strip() != "":
        parsed_amount = parse_exact_decimal(raw_amount, field_name="suggested amount")

    raw_order = data.get("order_number")
    order_number = str(raw_order).strip().lstrip("#") if raw_order is not None else ""

    return {
        "order_number": order_number,
        "amount": parsed_amount,
        "reason_category": reason,
        "urgency": urgency,
        "suggested_reply": suggested_reply.strip(),
        "prompt_injection_detected": bool(data.get("prompt_injection_detected", False)),
        "guardrail_warnings": list(data.get("guardrail_warnings") or []),
        "prompt_version": str(data.get("prompt_version") or ""),
        "provider": str(data.get("provider") or ""),
        "model": str(data.get("model") or ""),
    }


def _call_assistant(
    *,
    request_id: str,
    customer_message: str,
    extra_headers: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    headers = {
        "X-Service-Token": settings.ASSISTANT_SERVICE_TOKEN,
        "Content-Type": "application/json",
    }
    if extra_headers:
        headers.update(extra_headers)

    with httpx.Client(timeout=settings.ASSISTANT_TIMEOUT_SECONDS) as client:
        resp = client.post(
            f"{settings.ASSISTANT_URL}/triage",
            json={"request_id": request_id, "customer_message": customer_message},
            headers=headers,
        )
        resp.raise_for_status()
        return resp.json()


def intake_customer_message(
    *,
    raw_message: str,
    order_number: Optional[str] = None,
    amount: Any = None,
    reason_category: Optional[str] = None,
    urgency: Optional[str] = None,
    run_assistant: bool = True,
    assistant_extra_headers: Optional[dict[str, str]] = None,
) -> RefundRequest:
    """Create a refund request and enrich it via the assistant if available.

    Guarantee (Case 3): The request is persisted in PostgreSQL FIRST so that even if
    `assistant` is stopped or returns broken JSON, the request still lands in the queue
    for manual handling.
    """
    message = (raw_message or "").strip()
    if not message:
        raise DomainValidationError("Customer message cannot be empty.")

    explicit_amount: Optional[Decimal] = None
    if amount is not None and str(amount).strip() != "":
        explicit_amount = parse_exact_decimal(amount, field_name="amount")

    linked_order: Optional[Order] = None
    clean_order_number = (order_number or "").strip().lstrip("#")
    if clean_order_number:
        linked_order = Order.objects.filter(order_number=clean_order_number).first()
        if linked_order is None and explicit_amount is not None:
            raise DomainValidationError(f"Order #{clean_order_number} does not exist.")

    # Direct creation with explicit order & amount enforces exact remaining balance immediately (Case 5)
    if linked_order is not None and explicit_amount is not None:
        with transaction.atomic():
            locked_order = Order.objects.select_for_update().get(pk=linked_order.pk)
            remaining = locked_order.remaining_refundable_amount()
            if explicit_amount > remaining:
                raise DomainValidationError(
                    f"Refund of {explicit_amount:.2f} {locked_order.currency} exceeds remaining "
                    f"refundable balance of {remaining:.2f} {locked_order.currency} "
                    f"on order #{locked_order.order_number}."
                )
            refund = RefundRequest.objects.create(
                raw_message=message,
                order=locked_order,
                requested_order_number=locked_order.order_number,
                amount=explicit_amount,
                currency=locked_order.currency,
                reason_category=reason_category if reason_category in VALID_REASONS else "other",
                urgency=urgency if urgency in VALID_URGENCIES else "medium",
                requires_second_approval=_requires_second_approval(explicit_amount),
                assistant_status=(
                    RefundRequest.ASSISTANT_PENDING
                    if run_assistant
                    else RefundRequest.ASSISTANT_NOT_RUN
                ),
                status=RefundRequest.STATUS_RECEIVED,
            )
    else:
        refund = RefundRequest.objects.create(
            raw_message=message,
            order=linked_order,
            requested_order_number=clean_order_number,
            amount=explicit_amount,
            reason_category=reason_category if reason_category in VALID_REASONS else "other",
            urgency=urgency if urgency in VALID_URGENCIES else "medium",
            requires_second_approval=_requires_second_approval(explicit_amount),
            assistant_status=(
                RefundRequest.ASSISTANT_PENDING
                if run_assistant
                else RefundRequest.ASSISTANT_NOT_RUN
            ),
            status=RefundRequest.STATUS_RECEIVED,
        )

    AuditLog.objects.create(
        refund_request=refund,
        actor="customer",
        action="received",
        details={"raw_message_length": len(message)},
    )

    if not run_assistant:
        return refund

    # Enrich via assistant — failures NEVER block the request from landing in the queue
    try:
        raw_payload = _call_assistant(
            request_id=str(refund.id),
            customer_message=message,
            extra_headers=assistant_extra_headers,
        )
        validated = _validate_assistant_payload(raw_payload)
    except (httpx.HTTPError, httpx.TimeoutException) as exc:
        logger.warning("Assistant unavailable for refund %s: %s", refund.id, exc)
        refund.assistant_status = RefundRequest.ASSISTANT_UNAVAILABLE
        refund.assistant_error = f"Assistant unavailable: {exc}"
        refund.guardrail_warnings = [
            "Assistant service unavailable — queued for manual agent triage."
        ]
        refund.save(update_fields=["assistant_status", "assistant_error", "guardrail_warnings", "updated_at"])
        AuditLog.objects.create(
            refund_request=refund,
            actor="system",
            action="assistant_fallback",
            details={"reason": "unavailable", "error": str(exc)},
        )
        return refund
    except (ValueError, DomainValidationError) as exc:
        logger.warning("Assistant returned invalid payload for refund %s: %s", refund.id, exc)
        refund.assistant_status = RefundRequest.ASSISTANT_INVALID
        refund.assistant_error = f"Invalid assistant output: {exc}"
        refund.guardrail_warnings = [
            "Assistant returned invalid/broken JSON — queued for manual agent triage."
        ]
        refund.save(update_fields=["assistant_status", "assistant_error", "guardrail_warnings", "updated_at"])
        AuditLog.objects.create(
            refund_request=refund,
            actor="system",
            action="assistant_fallback",
            details={"reason": "invalid_response", "error": str(exc)},
        )
        return refund

    # Apply suggestion as draft fields (never overrides explicitly supplied fields)
    warnings = list(validated["guardrail_warnings"])
    suggested_order_num = validated["order_number"]
    if not refund.requested_order_number and suggested_order_num:
        refund.requested_order_number = suggested_order_num
    if refund.order is None and refund.requested_order_number:
        refund.order = Order.objects.filter(order_number=refund.requested_order_number).first()
        if refund.order is None:
            warnings.append(
                f"Suggested order #{refund.requested_order_number} was not found in core."
            )

    if refund.amount is None and validated["amount"] is not None:
        refund.amount = validated["amount"]

    if refund.order is not None and refund.amount is not None:
        remaining = refund.order.remaining_refundable_amount(exclude_refund_id=refund.pk)
        if refund.amount > remaining:
            warnings.append(
                f"Suggested amount ({refund.amount:.2f} EGP) exceeds order #{refund.order.order_number} "
                f"remaining refundable balance ({remaining:.2f} EGP). Approval is blocked until adjusted."
            )

    refund.reason_category = validated["reason_category"]
    refund.urgency = validated["urgency"]
    refund.agent_reply = validated["suggested_reply"]
    refund.assistant_status = RefundRequest.ASSISTANT_COMPLETED
    refund.assistant_suggestion = raw_payload
    refund.assistant_prompt_version = validated["prompt_version"]
    refund.assistant_provider = validated["provider"]
    refund.assistant_model = validated["model"]
    refund.prompt_injection_detected = validated["prompt_injection_detected"]
    refund.guardrail_warnings = warnings
    refund.requires_second_approval = _requires_second_approval(refund.amount)
    refund.status = RefundRequest.STATUS_TRIAGED
    refund.save()

    AuditLog.objects.create(
        refund_request=refund,
        actor="assistant",
        action="triaged",
        details={
            "prompt_version": refund.assistant_prompt_version,
            "provider": refund.assistant_provider,
            "prompt_injection_detected": refund.prompt_injection_detected,
            "suggested_order": suggested_order_num,
            "suggested_amount": f"{validated['amount']:.2f}" if validated["amount"] else None,
        },
    )
    return refund


def update_refund_suggestion(
    *,
    refund_id: uuid.UUID,
    agent: Agent,
    data: dict[str, Any],
) -> RefundRequest:
    """Allow an agent to edit the assistant's suggestion before approval."""
    with transaction.atomic():
        refund = RefundRequest.objects.select_for_update().get(pk=refund_id)
        if refund.status not in (
            RefundRequest.STATUS_RECEIVED,
            RefundRequest.STATUS_TRIAGED,
        ):
            raise DomainValidationError(
                f"Cannot edit refund while in '{refund.status}' status."
            )

        changes: dict[str, Any] = {}
        if "order_number" in data:
            order_num = str(data["order_number"] or "").strip().lstrip("#")
            refund.requested_order_number = order_num
            refund.order = (
                Order.objects.filter(order_number=order_num).first() if order_num else None
            )
            changes["order_number"] = order_num

        if "amount" in data:
            parsed_amount = parse_exact_decimal(data["amount"], field_name="amount")
            refund.amount = parsed_amount
            changes["amount"] = f"{parsed_amount:.2f}"

        if "reason_category" in data and data["reason_category"]:
            if data["reason_category"] not in VALID_REASONS:
                raise DomainValidationError("Invalid reason_category.")
            refund.reason_category = data["reason_category"]
            changes["reason_category"] = refund.reason_category

        if "urgency" in data and data["urgency"]:
            if data["urgency"] not in VALID_URGENCIES:
                raise DomainValidationError("Invalid urgency.")
            refund.urgency = data["urgency"]
            changes["urgency"] = refund.urgency

        if "agent_reply" in data:
            refund.agent_reply = str(data["agent_reply"] or "").strip()
            changes["agent_reply_updated"] = True

        # Recompute warnings and dual-approval flag
        warnings = [
            w
            for w in (refund.guardrail_warnings or [])
            if "exceeds order" not in w.lower() and "was not found" not in w.lower()
        ]
        if refund.requested_order_number and refund.order is None:
            warnings.append(f"Order #{refund.requested_order_number} was not found in core.")
        elif refund.order is not None and refund.amount is not None:
            remaining = refund.order.remaining_refundable_amount(exclude_refund_id=refund.pk)
            if refund.amount > remaining:
                warnings.append(
                    f"Amount ({refund.amount:.2f} EGP) exceeds order #{refund.order.order_number} "
                    f"remaining refundable balance ({remaining:.2f} EGP)."
                )

        refund.guardrail_warnings = warnings
        refund.requires_second_approval = _requires_second_approval(refund.amount)
        refund.suggestion_edited_by_agent = True
        if refund.status == RefundRequest.STATUS_RECEIVED and refund.order and refund.amount:
            refund.status = RefundRequest.STATUS_TRIAGED
        refund.save()

        AuditLog.objects.create(
            refund_request=refund,
            actor=agent.username,
            action="edited",
            details=changes,
        )
        return refund


def approve_refund(
    *,
    refund_id: uuid.UUID,
    agent: Agent,
    dispatch_async: bool = True,
) -> tuple[RefundRequest, bool]:
    """Approve a refund with strict concurrency safety, balance checks, and 5,000 EGP dual approval.

    Rules:
    - <= 5,000.00 EGP: Auto-proceeds to approved & payout on the 1st agent's approval (no manager needed).
    - > 5,000.00 EGP: 1st agent moves to `pending_second_approval`; a DIFFERENT agent (e.g., manager)
      must grant the 2nd approval before moving money.
    - Total committed refunds on an Order can NEVER exceed `order.total_amount` (exact Decimal math).
    - Uses deterministic row locks (`Order` -> `RefundRequest`) PLUS atomic compare-and-swap UPDATE
      on `payout_dispatched_at IS NULL` so double-clicks and simultaneous approvals pay strictly ONCE.

    Returns:
        (updated_refund, payout_triggered)
    """
    should_dispatch_payout = False
    db_guard = _SQLITE_WRITE_LOCK if connection.vendor == "sqlite" else contextlib.nullcontext()

    with db_guard, transaction.atomic():
        # Fetch order_id first so we always acquire locks in deterministic order: Order -> RefundRequest
        order_id = (
            RefundRequest.objects.filter(pk=refund_id)
            .values_list("order_id", flat=True)
            .first()
        )
        if order_id is None:
            # Lock refund to give a clear validation error if order is missing
            refund = RefundRequest.objects.select_for_update().get(pk=refund_id)
            if refund.requested_order_number:
                found = Order.objects.filter(order_number=refund.requested_order_number).first()
                if found is not None:
                    order_id = found.pk
                    refund.order = found
                    refund.save(update_fields=["order"])
            if order_id is None:
                raise DomainValidationError(
                    "Cannot approve refund: valid order_number is required and must exist in core."
                )

        locked_order = Order.objects.select_for_update().get(pk=order_id)
        refund = RefundRequest.objects.select_for_update().get(pk=refund_id)

        if refund.status in (
            RefundRequest.STATUS_APPROVED,
            RefundRequest.STATUS_PAID,
            RefundRequest.STATUS_UNCERTAIN,
        ):
            raise ConflictError(
                f"Refund is already in '{refund.status}' status and cannot be approved again."
            )

        if refund.status == RefundRequest.STATUS_REJECTED:
            raise DomainValidationError("Cannot approve a rejected refund request.")

        if refund.status == RefundRequest.STATUS_FAILED:
            raise DomainValidationError(
                "Refund payout previously failed; use the retry-payout action instead."
            )

        if refund.amount is None or refund.amount <= Decimal("0.00"):
            raise DomainValidationError("A positive decimal refund amount is required before approval.")

        # Exact Decimal balance check across all active/paid/uncertain refunds on this Order (Case 5)
        committed = locked_order.committed_refund_total(exclude_refund_id=refund.pk)
        remaining = (locked_order.total_amount - committed).quantize(Decimal("0.01"))
        if refund.amount > remaining:
            raise DomainValidationError(
                f"Refund of {refund.amount:.2f} {locked_order.currency} exceeds remaining "
                f"refundable balance of {remaining:.2f} {locked_order.currency} "
                f"on order #{locked_order.order_number} (paid {locked_order.total_amount:.2f}, "
                f"already refunded {committed:.2f})."
            )

        now = timezone.now()
        needs_second = _requires_second_approval(refund.amount)

        if not needs_second:
            # <= 5,000 EGP: Single-agent approval auto-proceeds directly to payout (no manager needed)
            updated = RefundRequest.objects.filter(
                pk=refund.pk,
                status__in=[RefundRequest.STATUS_RECEIVED, RefundRequest.STATUS_TRIAGED],
                payout_dispatched_at__isnull=True,
            ).update(
                status=RefundRequest.STATUS_APPROVED,
                requires_second_approval=False,
                first_approved_by=agent,
                first_approved_at=now,
                payout_dispatched_at=now,
                version=F("version") + 1,
                updated_at=now,
            )
            if updated != 1:
                raise ConflictError("Refund was already approved by a concurrent request.")

            AuditLog.objects.create(
                refund_request=refund,
                actor=agent.username,
                action="approved",
                details={
                    "amount": f"{refund.amount:.2f}",
                    "threshold": f"{settings.DUAL_APPROVAL_THRESHOLD_EGP:.2f}",
                    "auto_accepted_without_manager": True,
                    "role": agent.role,
                },
            )
            should_dispatch_payout = True

        else:
            # > 5,000 EGP: Two-step approval from two distinct agents (e.g., Agent + Manager)
            if refund.status in (RefundRequest.STATUS_RECEIVED, RefundRequest.STATUS_TRIAGED):
                updated = RefundRequest.objects.filter(
                    pk=refund.pk,
                    status__in=[RefundRequest.STATUS_RECEIVED, RefundRequest.STATUS_TRIAGED],
                    first_approved_by__isnull=True,
                ).update(
                    status=RefundRequest.STATUS_PENDING_SECOND_APPROVAL,
                    requires_second_approval=True,
                    first_approved_by=agent,
                    first_approved_at=now,
                    version=F("version") + 1,
                    updated_at=now,
                )
                if updated != 1:
                    raise ConflictError(
                        "First approval was already recorded by a concurrent request."
                    )

                AuditLog.objects.create(
                    refund_request=refund,
                    actor=agent.username,
                    action="first_approved",
                    details={
                        "amount": f"{refund.amount:.2f}",
                        "threshold": f"{settings.DUAL_APPROVAL_THRESHOLD_EGP:.2f}",
                        "awaiting": "Second approval from a different agent (e.g., manager)",
                        "role": agent.role,
                    },
                )
                should_dispatch_payout = False

            elif refund.status == RefundRequest.STATUS_PENDING_SECOND_APPROVAL:
                if refund.first_approved_by_id == agent.id:
                    raise DomainValidationError(
                        "Refunds above 5,000.00 EGP require a second approval from a DIFFERENT agent (e.g., manager)."
                    )

                updated = (
                    RefundRequest.objects.filter(
                        pk=refund.pk,
                        status=RefundRequest.STATUS_PENDING_SECOND_APPROVAL,
                        payout_dispatched_at__isnull=True,
                    )
                    .exclude(first_approved_by_id=agent.id)
                    .update(
                        status=RefundRequest.STATUS_APPROVED,
                        second_approved_by=agent,
                        second_approved_at=now,
                        payout_dispatched_at=now,
                        version=F("version") + 1,
                        updated_at=now,
                    )
                )
                if updated != 1:
                    raise ConflictError(
                        "Second approval was already completed by a concurrent request."
                    )

                AuditLog.objects.create(
                    refund_request=refund,
                    actor=agent.username,
                    action="second_approved",
                    details={
                        "amount": f"{refund.amount:.2f}",
                        "first_approver": refund.first_approved_by.username
                        if refund.first_approved_by
                        else None,
                        "second_approver": agent.username,
                        "role": agent.role,
                    },
                )
                should_dispatch_payout = True

        refund.refresh_from_db()

    if should_dispatch_payout:
        if dispatch_async:
            thread = threading.Thread(
                target=_run_payout_in_background,
                args=(refund.pk,),
                daemon=True,
                name=f"payout-{refund.pk}",
            )
            thread.start()
        else:
            execute_payout(refund.pk)
            refund.refresh_from_db()

    return refund, should_dispatch_payout


def reject_refund(
    *,
    refund_id: uuid.UUID,
    agent: Agent,
    reason: str = "",
) -> RefundRequest:
    with transaction.atomic():
        refund = RefundRequest.objects.select_for_update().get(pk=refund_id)
        if refund.status in (
            RefundRequest.STATUS_APPROVED,
            RefundRequest.STATUS_PAID,
            RefundRequest.STATUS_UNCERTAIN,
        ):
            raise DomainValidationError(
                f"Cannot reject a refund that is already '{refund.status}'."
            )
        if refund.status == RefundRequest.STATUS_REJECTED:
            raise ConflictError("Refund request is already rejected.")

        now = timezone.now()
        refund.status = RefundRequest.STATUS_REJECTED
        refund.rejected_by = agent
        refund.rejected_at = now
        refund.rejection_reason = (reason or "").strip()
        refund.version += 1
        refund.save()

        AuditLog.objects.create(
            refund_request=refund,
            actor=agent.username,
            action="rejected",
            details={"reason": refund.rejection_reason},
        )
        return refund


def _run_payout_in_background(refund_id: uuid.UUID) -> None:
    close_old_connections()
    try:
        execute_payout(refund_id)
    except Exception:
        logger.exception("Unhandled error while executing payout for refund %s", refund_id)
    finally:
        close_old_connections()


def execute_payout(
    refund_id: uuid.UUID,
    *,
    http_client: Optional[httpx.Client] = None,
    max_retries: Optional[int] = None,
    backoff_base: Optional[float] = None,
) -> RefundRequest:
    """Execute idempotent refund payout against `legacy-pay` with bounded retries.

    Guarantee (Case 2):
    - Every retry reuses the exact same `refund.idempotency_key`.
    - If `legacy-pay` pays and then times out, the retry receives `idempotent_replay=True`
      with the original `provider_reference` — money moves strictly once.
    - If all retries time out and the result is never learned, status transitions to `uncertain`
      (never `failed`) so no agent can accidentally trigger a duplicate payout before reconciliation.
    """
    refund = RefundRequest.objects.select_related("order").get(pk=refund_id)
    if refund.status == RefundRequest.STATUS_PAID:
        return refund
    if refund.status != RefundRequest.STATUS_APPROVED:
        return refund
    if refund.order is None or refund.amount is None:
        raise DomainValidationError("Refund is missing order or amount for payout.")

    retries = max_retries if max_retries is not None else settings.LEGACY_PAY_MAX_RETRIES
    backoff = (
        backoff_base if backoff_base is not None else settings.LEGACY_PAY_BACKOFF_BASE_SECONDS
    )
    existing_attempts = refund.payout_attempts.count()
    saw_uncertain_timeout = False
    last_error = ""

    payload = {
        "idempotency_key": refund.idempotency_key,
        "order_number": refund.order.order_number,
        "amount": f"{refund.amount:.2f}",
        "currency": refund.currency,
    }
    headers = {
        "X-Service-Token": settings.LEGACY_PAY_SERVICE_TOKEN,
        "Content-Type": "application/json",
    }

    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=settings.LEGACY_PAY_TIMEOUT_SECONDS)

    try:
        for idx in range(1, retries + 1):
            attempt_no = existing_attempts + idx
            started = time.perf_counter()
            try:
                resp = client.post(
                    f"{settings.LEGACY_PAY_URL}/refunds",
                    json=payload,
                    headers=headers,
                )
                latency_ms = int((time.perf_counter() - started) * 1000)

                if resp.status_code == 200:
                    data = resp.json()
                    provider_ref = str(data.get("provider_reference") or "")
                    is_replay = bool(data.get("idempotent_replay", False))
                    db_guard = (
                        _SQLITE_WRITE_LOCK
                        if connection.vendor == "sqlite"
                        else contextlib.nullcontext()
                    )
                    with db_guard:
                        PayoutAttempt.objects.create(
                            refund_request=refund,
                            attempt_number=attempt_no,
                            idempotency_key=refund.idempotency_key,
                            outcome=(
                                PayoutAttempt.OUTCOME_IDEMPOTENT_REPLAY
                                if is_replay
                                else PayoutAttempt.OUTCOME_SUCCESS
                            ),
                            http_status=200,
                            provider_reference=provider_ref,
                            latency_ms=latency_ms,
                        )
                        now = timezone.now()
                        refund.status = RefundRequest.STATUS_PAID
                        refund.provider_reference = provider_ref
                        refund.paid_at = now
                        refund.last_payout_error = ""
                        refund.version += 1
                        refund.save(
                            update_fields=[
                                "status",
                                "provider_reference",
                                "paid_at",
                                "last_payout_error",
                                "version",
                                "updated_at",
                            ]
                        )
                        AuditLog.objects.create(
                            refund_request=refund,
                            actor="core-payout-worker",
                            action="paid",
                            details={
                                "provider_reference": provider_ref,
                                "idempotency_key": refund.idempotency_key,
                                "attempt_number": attempt_no,
                                "idempotent_replay": is_replay,
                            },
                        )
                    return refund

                if resp.status_code == 504:
                    saw_uncertain_timeout = True
                    last_error = f"HTTP 504 Gateway Timeout from legacy-pay: {resp.text[:200]}"
                    PayoutAttempt.objects.create(
                        refund_request=refund,
                        attempt_number=attempt_no,
                        idempotency_key=refund.idempotency_key,
                        outcome=PayoutAttempt.OUTCOME_TIMEOUT,
                        http_status=504,
                        error_message=last_error,
                        latency_ms=latency_ms,
                    )
                else:
                    last_error = f"HTTP {resp.status_code} from legacy-pay: {resp.text[:200]}"
                    PayoutAttempt.objects.create(
                        refund_request=refund,
                        attempt_number=attempt_no,
                        idempotency_key=refund.idempotency_key,
                        outcome=PayoutAttempt.OUTCOME_FAILED,
                        http_status=resp.status_code,
                        error_message=last_error,
                        latency_ms=latency_ms,
                    )

            except (httpx.TimeoutException, httpx.ReadTimeout, httpx.RemoteProtocolError) as exc:
                latency_ms = int((time.perf_counter() - started) * 1000)
                saw_uncertain_timeout = True
                last_error = f"Timeout/dropped response from legacy-pay: {exc}"
                PayoutAttempt.objects.create(
                    refund_request=refund,
                    attempt_number=attempt_no,
                    idempotency_key=refund.idempotency_key,
                    outcome=PayoutAttempt.OUTCOME_TIMEOUT,
                    http_status=None,
                    error_message=last_error,
                    latency_ms=latency_ms,
                )
            except httpx.HTTPError as exc:
                latency_ms = int((time.perf_counter() - started) * 1000)
                last_error = f"Network error calling legacy-pay: {exc}"
                PayoutAttempt.objects.create(
                    refund_request=refund,
                    attempt_number=attempt_no,
                    idempotency_key=refund.idempotency_key,
                    outcome=PayoutAttempt.OUTCOME_FAILED,
                    http_status=None,
                    error_message=last_error,
                    latency_ms=latency_ms,
                )

            if idx < retries and backoff > 0:
                time.sleep(backoff * (2 ** (idx - 1)))
    finally:
        if owns_client:
            client.close()

    # All retries exhausted
    if saw_uncertain_timeout:
        refund.status = RefundRequest.STATUS_UNCERTAIN
        action = "payout_uncertain"
    else:
        refund.status = RefundRequest.STATUS_FAILED
        action = "payout_failed"

    refund.last_payout_error = last_error
    refund.version += 1
    refund.save(update_fields=["status", "last_payout_error", "version", "updated_at"])
    AuditLog.objects.create(
        refund_request=refund,
        actor="core-payout-worker",
        action=action,
        details={
            "idempotency_key": refund.idempotency_key,
            "error": last_error,
            "saw_uncertain_timeout": saw_uncertain_timeout,
        },
    )
    return refund


def reconcile_uncertain_refund(
    *,
    refund_id: uuid.UUID,
    agent: Agent,
    http_client: Optional[httpx.Client] = None,
) -> RefundRequest:
    """Safely reconcile an `uncertain` payout by querying legacy-pay by idempotency_key."""
    refund = RefundRequest.objects.get(pk=refund_id)
    if refund.status != RefundRequest.STATUS_UNCERTAIN:
        raise DomainValidationError("Only 'uncertain' refunds can be reconciled.")

    headers = {"X-Service-Token": settings.LEGACY_PAY_SERVICE_TOKEN}
    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=settings.LEGACY_PAY_TIMEOUT_SECONDS)

    try:
        resp = client.get(
            f"{settings.LEGACY_PAY_URL}/refunds/{refund.idempotency_key}",
            headers=headers,
        )
    except httpx.HTTPError as exc:
        raise DomainValidationError(f"Could not reach legacy-pay to reconcile: {exc}") from exc
    finally:
        if owns_client:
            client.close()

    if resp.status_code == 200:
        data = resp.json()
        provider_ref = str(data.get("provider_reference") or "")
        refund.status = RefundRequest.STATUS_PAID
        refund.provider_reference = provider_ref
        refund.paid_at = timezone.now()
        refund.last_payout_error = ""
        refund.version += 1
        refund.save()
        AuditLog.objects.create(
            refund_request=refund,
            actor=agent.username,
            action="reconciled_paid",
            details={"provider_reference": provider_ref, "idempotency_key": refund.idempotency_key},
        )
        return refund

    if resp.status_code == 404:
        refund.status = RefundRequest.STATUS_FAILED
        refund.last_payout_error = "Reconciliation confirmed legacy-pay never settled this payout."
        refund.version += 1
        refund.save()
        AuditLog.objects.create(
            refund_request=refund,
            actor=agent.username,
            action="reconciled_unpaid",
            details={"idempotency_key": refund.idempotency_key},
        )
        return refund

    raise DomainValidationError(
        f"Unexpected response from legacy-pay during reconciliation: HTTP {resp.status_code}"
    )


def retry_failed_payout(
    *,
    refund_id: uuid.UUID,
    agent: Agent,
    dispatch_async: bool = True,
) -> RefundRequest:
    """Retry a cleanly failed payout using the exact same idempotency_key."""
    with transaction.atomic():
        refund = RefundRequest.objects.select_for_update().get(pk=refund_id)
        if refund.status != RefundRequest.STATUS_FAILED:
            raise DomainValidationError("Only 'failed' refunds can be retried.")
        refund.status = RefundRequest.STATUS_APPROVED
        refund.last_payout_error = ""
        refund.version += 1
        refund.save(update_fields=["status", "last_payout_error", "version", "updated_at"])
        AuditLog.objects.create(
            refund_request=refund,
            actor=agent.username,
            action="payout_retry_requested",
            details={"idempotency_key": refund.idempotency_key},
        )

    if dispatch_async:
        thread = threading.Thread(
            target=_run_payout_in_background,
            args=(refund.pk,),
            daemon=True,
            name=f"payout-retry-{refund.pk}",
        )
        thread.start()
    else:
        execute_payout(refund.pk)
        refund.refresh_from_db()
    return refund
