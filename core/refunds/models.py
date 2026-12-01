"""Domain models for Move Money / Transfer (Refund Desk) stored in PostgreSQL.

All monetary values strictly use `DecimalField(max_digits=12, decimal_places=2)` — never floats.
Database constraints enforce positive amounts, unique idempotency keys, and distinct dual approvers.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from django.db import models
from django.db.models import CheckConstraint, F, Q, Sum


class Agent(models.Model):
    ROLE_AGENT = "agent"
    ROLE_MANAGER = "manager"
    ROLE_CHOICES = [
        (ROLE_AGENT, "Support Agent"),
        (ROLE_MANAGER, "Manager"),
    ]

    username = models.CharField(max_length=64, unique=True)
    full_name = models.CharField(max_length=128)
    role = models.CharField(max_length=16, choices=ROLE_CHOICES, default=ROLE_AGENT)
    email = models.EmailField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["role", "full_name"]

    def __str__(self) -> str:
        return f"{self.full_name} ({self.role})"


class Order(models.Model):
    order_number = models.CharField(max_length=64, unique=True, db_index=True)
    customer_name = models.CharField(max_length=128)
    customer_email = models.EmailField(blank=True, default="")
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="EGP")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["order_number"]
        constraints = [
            CheckConstraint(
                condition=Q(total_amount__gt=Decimal("0.00")),
                name="order_total_amount_positive",
            )
        ]

    def committed_refund_total(self, exclude_refund_id: uuid.UUID | None = None) -> Decimal:
        """Exact decimal sum of all approved, paid, or uncertain refunds on this order."""
        qs = self.refund_requests.filter(
            status__in=[
                RefundRequest.STATUS_APPROVED,
                RefundRequest.STATUS_PAID,
                RefundRequest.STATUS_UNCERTAIN,
            ]
        )
        if exclude_refund_id is not None:
            qs = qs.exclude(pk=exclude_refund_id)
        total = qs.aggregate(total=Sum("amount"))["total"]
        return (total or Decimal("0.00")).quantize(Decimal("0.01"))

    def remaining_refundable_amount(self, exclude_refund_id: uuid.UUID | None = None) -> Decimal:
        remaining = self.total_amount - self.committed_refund_total(
            exclude_refund_id=exclude_refund_id
        )
        return remaining.quantize(Decimal("0.01"))

    def __str__(self) -> str:
        return f"Order #{self.order_number} ({self.total_amount} {self.currency})"


class RefundRequest(models.Model):
    STATUS_RECEIVED = "received"
    STATUS_TRIAGED = "triaged"
    STATUS_PENDING_SECOND_APPROVAL = "pending_second_approval"
    STATUS_APPROVED = "approved"
    STATUS_REJECTED = "rejected"
    STATUS_PAID = "paid"
    STATUS_FAILED = "failed"
    STATUS_UNCERTAIN = "uncertain"

    STATUS_CHOICES = [
        (STATUS_RECEIVED, "Received"),
        (STATUS_TRIAGED, "Triaged"),
        (STATUS_PENDING_SECOND_APPROVAL, "Pending 2nd Approval (Manager)"),
        (STATUS_APPROVED, "Approved"),
        (STATUS_REJECTED, "Rejected"),
        (STATUS_PAID, "Paid"),
        (STATUS_FAILED, "Failed"),
        (STATUS_UNCERTAIN, "Uncertain (Needs Reconciliation)"),
    ]

    ASSISTANT_PENDING = "pending"
    ASSISTANT_COMPLETED = "completed"
    ASSISTANT_UNAVAILABLE = "unavailable"
    ASSISTANT_INVALID = "invalid_response"
    ASSISTANT_NOT_RUN = "not_run"

    ASSISTANT_STATUS_CHOICES = [
        (ASSISTANT_PENDING, "Pending"),
        (ASSISTANT_COMPLETED, "Completed"),
        (ASSISTANT_UNAVAILABLE, "Unavailable"),
        (ASSISTANT_INVALID, "Invalid Response"),
        (ASSISTANT_NOT_RUN, "Not Run"),
    ]

    REASON_CHOICES = [
        ("damaged_item", "Damaged Item"),
        ("late_delivery", "Late Delivery"),
        ("wrong_item", "Wrong Item"),
        ("missing_item", "Missing Item"),
        ("cancelled_order", "Cancelled Order"),
        ("duplicate_charge", "Duplicate Charge"),
        ("quality_issue", "Quality Issue"),
        ("other", "Other"),
    ]

    URGENCY_CHOICES = [
        ("low", "Low"),
        ("medium", "Medium"),
        ("high", "High"),
        ("critical", "Critical"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    raw_message = models.TextField()

    # Editable working fields (initialized from assistant suggestion, editable by agent)
    order = models.ForeignKey(
        Order,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="refund_requests",
    )
    requested_order_number = models.CharField(max_length=64, blank=True, default="")
    amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=3, default="EGP")
    reason_category = models.CharField(max_length=32, choices=REASON_CHOICES, default="other")
    urgency = models.CharField(max_length=16, choices=URGENCY_CHOICES, default="medium")
    agent_reply = models.TextField(blank=True, default="")

    # Immutable assistant suggestion snapshot & guardrail metadata
    assistant_status = models.CharField(
        max_length=24, choices=ASSISTANT_STATUS_CHOICES, default=ASSISTANT_PENDING
    )
    assistant_suggestion = models.JSONField(null=True, blank=True)
    assistant_prompt_version = models.CharField(max_length=32, blank=True, default="")
    assistant_provider = models.CharField(max_length=32, blank=True, default="")
    assistant_model = models.CharField(max_length=64, blank=True, default="")
    assistant_error = models.TextField(blank=True, default="")
    prompt_injection_detected = models.BooleanField(default=False)
    guardrail_warnings = models.JSONField(default=list, blank=True)
    suggestion_edited_by_agent = models.BooleanField(default=False)

    # Lifecycle & Dual-Approval state
    status = models.CharField(
        max_length=32, choices=STATUS_CHOICES, default=STATUS_RECEIVED, db_index=True
    )
    requires_second_approval = models.BooleanField(default=False)
    first_approved_by = models.ForeignKey(
        Agent,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="first_approvals",
    )
    first_approved_at = models.DateTimeField(null=True, blank=True)
    second_approved_by = models.ForeignKey(
        Agent,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="second_approvals",
    )
    second_approved_at = models.DateTimeField(null=True, blank=True)
    rejected_by = models.ForeignKey(
        Agent,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="rejections",
    )
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True, default="")

    # Money-movement & idempotency state (only `core` owns this)
    idempotency_key = models.CharField(max_length=128, unique=True, blank=True)
    provider_reference = models.CharField(max_length=128, blank=True, default="")
    payout_dispatched_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    last_payout_error = models.TextField(blank=True, default="")
    version = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            CheckConstraint(
                condition=Q(amount__isnull=True) | Q(amount__gt=Decimal("0.00")),
                name="refund_amount_positive_if_set",
            ),
            CheckConstraint(
                condition=(
                    Q(first_approved_by__isnull=True)
                    | Q(second_approved_by__isnull=True)
                    | ~Q(first_approved_by=F("second_approved_by"))
                ),
                name="refund_distinct_dual_approvers",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self.idempotency_key:
            self.idempotency_key = f"refund-{self.id}"
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"Refund {self.id} [{self.status}] {self.amount or '?'} {self.currency}"


class PayoutAttempt(models.Model):
    OUTCOME_SUCCESS = "success"
    OUTCOME_IDEMPOTENT_REPLAY = "idempotent_replay"
    OUTCOME_FAILED = "failed"
    OUTCOME_TIMEOUT = "timeout"

    OUTCOME_CHOICES = [
        (OUTCOME_SUCCESS, "Success"),
        (OUTCOME_IDEMPOTENT_REPLAY, "Idempotent Replay (Already Paid)"),
        (OUTCOME_FAILED, "Transient Failure"),
        (OUTCOME_TIMEOUT, "Timeout / Dropped Response"),
    ]

    refund_request = models.ForeignKey(
        RefundRequest, on_delete=models.CASCADE, related_name="payout_attempts"
    )
    attempt_number = models.PositiveIntegerField()
    idempotency_key = models.CharField(max_length=128)
    outcome = models.CharField(max_length=32, choices=OUTCOME_CHOICES)
    http_status = models.IntegerField(null=True, blank=True)
    provider_reference = models.CharField(max_length=128, blank=True, default="")
    error_message = models.TextField(blank=True, default="")
    latency_ms = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["attempt_number", "created_at"]


class AuditLog(models.Model):
    refund_request = models.ForeignKey(
        RefundRequest, on_delete=models.CASCADE, related_name="audit_logs"
    )
    actor = models.CharField(max_length=64)
    action = models.CharField(max_length=64)
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
