"""Automated tests for single-agent auto-accept (<= 5,000 EGP) vs dual-agent/manager approval (> 5,000 EGP)."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

import pytest

from refunds.models import Agent, Order, RefundRequest
from refunds.services import (
    DomainValidationError,
    approve_refund,
    execute_payout,
    reject_refund,
)
from refunds.tests.test_concurrency_and_idempotency import StatefulMockLegacyPay


@pytest.mark.django_db(transaction=True)
def test_refund_at_or_below_5000_auto_proceeds_without_manager() -> None:
    """Requests <= 5,000.00 EGP proceed directly to payout upon single agent approval."""
    maya = Agent.objects.create(username="maya_w1", full_name="Maya", role=Agent.ROLE_AGENT)
    order = Order.objects.create(
        order_number="W1-5000", customer_name="Boundary", total_amount=Decimal("6000.00")
    )
    refund = RefundRequest.objects.create(
        raw_message="Refund exact 5000.00 EGP",
        order=order,
        requested_order_number="W1-5000",
        amount=Decimal("5000.00"),
        status=RefundRequest.STATUS_TRIAGED,
    )
    provider = StatefulMockLegacyPay()

    with patch(
        "refunds.services.execute_payout",
        side_effect=lambda rid, **kw: execute_payout(
            rid, http_client=provider.make_client(), max_retries=2, backoff_base=0
        ),
    ):
        updated, triggered = approve_refund(refund_id=refund.pk, agent=maya, dispatch_async=False)

    assert triggered is True
    assert updated.status == RefundRequest.STATUS_PAID
    assert updated.requires_second_approval is False
    assert updated.first_approved_by == maya
    assert updated.second_approved_by is None
    assert len(provider.ledger) == 1


@pytest.mark.django_db(transaction=True)
def test_refund_above_5000_requires_second_different_agent_manager() -> None:
    """Requests > 5,000.00 EGP require 2nd approval from a different agent (e.g., manager); self-approval rejected."""
    maya = Agent.objects.create(username="maya_w2", full_name="Maya", role=Agent.ROLE_AGENT)
    sara = Agent.objects.create(username="sara_w2", full_name="Sara", role=Agent.ROLE_MANAGER)
    order = Order.objects.create(
        order_number="W2-9000", customer_name="VIP Customer", total_amount=Decimal("10000.00")
    )
    refund = RefundRequest.objects.create(
        raw_message="Refund 5000.01 EGP on order W2-9000",
        order=order,
        requested_order_number="W2-9000",
        amount=Decimal("5000.01"),
        status=RefundRequest.STATUS_TRIAGED,
    )
    provider = StatefulMockLegacyPay()

    # Step 1: Agent Maya approves -> moves to pending_second_approval, NO payout yet
    updated, triggered = approve_refund(refund_id=refund.pk, agent=maya, dispatch_async=False)
    assert triggered is False
    assert updated.status == RefundRequest.STATUS_PENDING_SECOND_APPROVAL
    assert updated.requires_second_approval is True
    assert updated.first_approved_by == maya
    assert len(provider.ledger) == 0

    # Step 2: Same agent Maya attempts second approval -> strictly refused!
    with pytest.raises(DomainValidationError, match="DIFFERENT agent"):
        approve_refund(refund_id=refund.pk, agent=maya, dispatch_async=False)
    assert len(provider.ledger) == 0

    # Step 3: Manager Sara gives 2nd approval -> approved & paid strictly once!
    with patch(
        "refunds.services.execute_payout",
        side_effect=lambda rid, **kw: execute_payout(
            rid, http_client=provider.make_client(), max_retries=2, backoff_base=0
        ),
    ):
        final, triggered_2 = approve_refund(refund_id=refund.pk, agent=sara, dispatch_async=False)

    assert triggered_2 is True
    assert final.status == RefundRequest.STATUS_PAID
    assert final.first_approved_by == maya
    assert final.second_approved_by == sara
    assert len(provider.ledger) == 1


@pytest.mark.django_db
def test_reject_workflow_blocks_future_approval() -> None:
    maya = Agent.objects.create(username="maya_rej", full_name="Maya", role=Agent.ROLE_AGENT)
    order = Order.objects.create(
        order_number="W3-100", customer_name="Reject Test", total_amount=Decimal("500.00")
    )
    refund = RefundRequest.objects.create(
        raw_message="Refund 200 EGP",
        order=order,
        requested_order_number="W3-100",
        amount=Decimal("200.00"),
        status=RefundRequest.STATUS_TRIAGED,
    )

    rejected = reject_refund(refund_id=refund.pk, agent=maya, reason="Outside return window")
    assert rejected.status == RefundRequest.STATUS_REJECTED
    assert rejected.rejected_by == maya

    with pytest.raises(DomainValidationError, match="rejected"):
        approve_refund(refund_id=refund.pk, agent=maya, dispatch_async=False)
