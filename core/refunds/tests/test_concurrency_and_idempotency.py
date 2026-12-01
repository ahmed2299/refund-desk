"""Automated tests for Case 1 (Concurrency / Double-Approve) and Case 2 (Pay-then-Timeout Retry Idempotency)."""

from __future__ import annotations

import threading
import uuid
from decimal import Decimal
from unittest.mock import patch

import httpx
import pytest
from django.db import close_old_connections

from refunds.models import Agent, Order, PayoutAttempt, RefundRequest
from refunds.services import (
    ConflictError,
    approve_refund,
    execute_payout,
    reconcile_uncertain_refund,
)


class StatefulMockLegacyPay:
    """In-memory mock of legacy-pay with an idempotent ledger + controllable timeout behavior."""

    def __init__(self, *, timeout_on_calls: set[int] | None = None, fail_on_calls: set[int] | None = None) -> None:
        self.lock = threading.Lock()
        self.call_count = 0
        self.ledger: dict[str, dict[str, str]] = {}
        self.timeout_on_calls = timeout_on_calls or set()
        self.fail_on_calls = fail_on_calls or set()

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.startswith("/refunds/"):
            key = request.url.path.split("/refunds/", 1)[1]
            with self.lock:
                record = self.ledger.get(key)
            if record is None:
                return httpx.Response(404, json={"detail": "Not found"})
            return httpx.Response(200, json={**record, "idempotent_replay": True})

        assert request.method == "POST" and request.url.path == "/refunds"
        import json

        body = json.loads(request.content.decode("utf-8"))
        key = body["idempotency_key"]

        with self.lock:
            self.call_count += 1
            current_call = self.call_count

            if current_call in self.fail_on_calls:
                return httpx.Response(503, json={"detail": "Temporary gateway outage"})

            created_new = key not in self.ledger
            if created_new:
                self.ledger[key] = {
                    "status": "paid",
                    "provider_reference": f"LP-TEST-{uuid.uuid4().hex[:8].upper()}",
                    "idempotency_key": key,
                    "order_number": body["order_number"],
                    "amount": body["amount"],
                    "currency": body["currency"],
                    "paid_at": "2026-12-01T12:00:00+00:00",
                }
            record = dict(self.ledger[key])

        # Simulate PAY-THEN-TIMEOUT: payment is already committed in self.ledger, then socket times out!
        if current_call in self.timeout_on_calls:
            raise httpx.ReadTimeout("Simulated timeout AFTER legacy-pay settled the refund")

        return httpx.Response(200, json={**record, "idempotent_replay": not created_new})

    def make_client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


@pytest.mark.django_db(transaction=True)
def test_case1_double_click_and_simultaneous_two_agent_approve_paid_once() -> None:
    """Case 1: Double-click Approve + two agents approving in the same second -> strictly paid once."""
    maya = Agent.objects.create(username="maya_c1", full_name="Maya", role=Agent.ROLE_AGENT)
    omar = Agent.objects.create(username="omar_c1", full_name="Omar", role=Agent.ROLE_AGENT)
    order = Order.objects.create(
        order_number="C1-100",
        customer_name="Concurrent Customer",
        total_amount=Decimal("1000.00"),
    )
    refund = RefundRequest.objects.create(
        raw_message="Refund 400 EGP for order C1-100",
        order=order,
        requested_order_number="C1-100",
        amount=Decimal("400.00"),
        status=RefundRequest.STATUS_TRIAGED,
    )

    provider = StatefulMockLegacyPay()
    dispatched_calls: list[uuid.UUID] = []
    dispatch_lock = threading.Lock()

    def tracked_execute_payout(refund_id: uuid.UUID, **kwargs) -> RefundRequest:
        with dispatch_lock:
            dispatched_calls.append(refund_id)
        with provider.make_client() as client:
            return execute_payout(refund_id, http_client=client, max_retries=2, backoff_base=0)

    # Fire 4 concurrent approvals at the exact same instant:
    # 2x Maya (double-click) + 2x Omar (two agents in the same second)
    barrier = threading.Barrier(4)
    outcomes: list[str] = []
    outcomes_lock = threading.Lock()

    def worker(agent: Agent) -> None:
        close_old_connections()
        barrier.wait()
        try:
            with patch("refunds.services.execute_payout", side_effect=tracked_execute_payout):
                _, triggered = approve_refund(
                    refund_id=refund.pk, agent=agent, dispatch_async=False
                )
            with outcomes_lock:
                outcomes.append("triggered" if triggered else "noop")
        except ConflictError:
            with outcomes_lock:
                outcomes.append("conflict")
        finally:
            close_old_connections()

    threads = [
        threading.Thread(target=worker, args=(maya,)),
        threading.Thread(target=worker, args=(maya,)),
        threading.Thread(target=worker, args=(omar,)),
        threading.Thread(target=worker, args=(omar,)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    refund.refresh_from_db()
    assert outcomes.count("triggered") == 1, f"Expected exactly 1 trigger, got {outcomes}"
    assert outcomes.count("conflict") == 3, f"Expected 3 conflicts, got {outcomes}"
    assert len(dispatched_calls) == 1
    assert len(provider.ledger) == 1
    assert provider.call_count == 1
    assert refund.status == RefundRequest.STATUS_PAID
    assert refund.provider_reference == provider.ledger[refund.idempotency_key]["provider_reference"]


@pytest.mark.django_db(transaction=True)
def test_case2_legacy_pay_pays_then_times_out_and_core_retries_paid_once() -> None:
    """Case 2: legacy-pay settles payment then times out; core retries with same idempotency_key -> paid once."""
    maya = Agent.objects.create(username="maya_c2", full_name="Maya", role=Agent.ROLE_AGENT)
    order = Order.objects.create(
        order_number="C2-200",
        customer_name="Timeout Customer",
        total_amount=Decimal("2000.00"),
    )
    refund = RefundRequest.objects.create(
        raw_message="Refund 750 EGP for order C2-200",
        order=order,
        requested_order_number="C2-200",
        amount=Decimal("750.00"),
        status=RefundRequest.STATUS_TRIAGED,
    )

    # Attempt 1 PAYS in legacy-pay ledger, then raises ReadTimeout.
    # Attempt 2 retries with the identical idempotency_key and gets idempotent_replay=True!
    provider = StatefulMockLegacyPay(timeout_on_calls={1})

    with patch(
        "refunds.services.execute_payout",
        side_effect=lambda rid, **kw: execute_payout(
            rid, http_client=provider.make_client(), max_retries=3, backoff_base=0
        ),
    ):
        refund, triggered = approve_refund(refund_id=refund.pk, agent=maya, dispatch_async=False)

    assert triggered is True
    refund.refresh_from_db()
    assert refund.status == RefundRequest.STATUS_PAID
    # Proof #1: Provider ledger holds strictly ONE settled payout across 2 HTTP calls
    assert provider.call_count == 2
    assert len(provider.ledger) == 1
    assert refund.provider_reference == provider.ledger[refund.idempotency_key]["provider_reference"]

    # Proof #2: Core's PayoutAttempt audit table records Attempt 1 = timeout, Attempt 2 = idempotent_replay
    attempts = list(PayoutAttempt.objects.filter(refund_request=refund).order_by("attempt_number"))
    assert len(attempts) == 2
    assert attempts[0].outcome == PayoutAttempt.OUTCOME_TIMEOUT
    assert attempts[0].idempotency_key == refund.idempotency_key
    assert attempts[1].outcome == PayoutAttempt.OUTCOME_IDEMPOTENT_REPLAY
    assert attempts[1].idempotency_key == refund.idempotency_key
    assert attempts[1].provider_reference == refund.provider_reference


@pytest.mark.django_db(transaction=True)
def test_uncertain_outcome_when_all_retries_timeout_then_safe_reconciliation() -> None:
    """Open-ended edge case: all retries time out -> status becomes `uncertain`, reconciled safely."""
    sara = Agent.objects.create(username="sara_rec", full_name="Sara", role=Agent.ROLE_MANAGER)
    order = Order.objects.create(
        order_number="C2-REC",
        customer_name="Reconcile Customer",
        total_amount=Decimal("1000.00"),
    )
    refund = RefundRequest.objects.create(
        raw_message="Refund 250 EGP for order C2-REC",
        order=order,
        requested_order_number="C2-REC",
        amount=Decimal("250.00"),
        status=RefundRequest.STATUS_TRIAGED,
    )

    # Every retry times out AFTER legacy-pay actually paid on attempt 1
    provider = StatefulMockLegacyPay(timeout_on_calls={1, 2, 3})

    with patch(
        "refunds.services.execute_payout",
        side_effect=lambda rid, **kw: execute_payout(
            rid, http_client=provider.make_client(), max_retries=3, backoff_base=0
        ),
    ):
        approve_refund(refund_id=refund.pk, agent=sara, dispatch_async=False)

    refund.refresh_from_db()
    assert refund.status == RefundRequest.STATUS_UNCERTAIN
    assert len(provider.ledger) == 1

    # Re-approving an uncertain refund is blocked (prevents double payment)
    with pytest.raises(ConflictError):
        approve_refund(refund_id=refund.pk, agent=sara, dispatch_async=False)

    # Reconciliation queries legacy-pay by idempotency_key and settles cleanly to `paid`
    with provider.make_client() as client:
        reconciled = reconcile_uncertain_refund(
            refund_id=refund.pk, agent=sara, http_client=client
        )
    assert reconciled.status == RefundRequest.STATUS_PAID
    assert reconciled.provider_reference == provider.ledger[refund.idempotency_key]["provider_reference"]
    assert len(provider.ledger) == 1
