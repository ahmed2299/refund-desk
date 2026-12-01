# Generated initial migration for refunds app
from decimal import Decimal
import uuid

import django.db.models.deletion
from django.db import migrations, models
from django.db.models import F, Q


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="Agent",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("username", models.CharField(max_length=64, unique=True)),
                ("full_name", models.CharField(max_length=128)),
                (
                    "role",
                    models.CharField(
                        choices=[("agent", "Support Agent"), ("manager", "Manager")],
                        default="agent",
                        max_length=16,
                    ),
                ),
                ("email", models.EmailField(blank=True, default="", max_length=254)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"ordering": ["role", "full_name"]},
        ),
        migrations.CreateModel(
            name="Order",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("order_number", models.CharField(db_index=True, max_length=64, unique=True)),
                ("customer_name", models.CharField(max_length=128)),
                ("customer_email", models.EmailField(blank=True, default="", max_length=254)),
                ("total_amount", models.DecimalField(decimal_places=2, max_digits=12)),
                ("currency", models.CharField(default="EGP", max_length=3)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "ordering": ["order_number"],
                "constraints": [
                    models.CheckConstraint(
                        condition=Q(total_amount__gt=Decimal("0.00")),
                        name="order_total_amount_positive",
                    )
                ],
            },
        ),
        migrations.CreateModel(
            name="RefundRequest",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("raw_message", models.TextField()),
                ("requested_order_number", models.CharField(blank=True, default="", max_length=64)),
                (
                    "amount",
                    models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True),
                ),
                ("currency", models.CharField(default="EGP", max_length=3)),
                (
                    "reason_category",
                    models.CharField(
                        choices=[
                            ("damaged_item", "Damaged Item"),
                            ("late_delivery", "Late Delivery"),
                            ("wrong_item", "Wrong Item"),
                            ("missing_item", "Missing Item"),
                            ("cancelled_order", "Cancelled Order"),
                            ("duplicate_charge", "Duplicate Charge"),
                            ("quality_issue", "Quality Issue"),
                            ("other", "Other"),
                        ],
                        default="other",
                        max_length=32,
                    ),
                ),
                (
                    "urgency",
                    models.CharField(
                        choices=[
                            ("low", "Low"),
                            ("medium", "Medium"),
                            ("high", "High"),
                            ("critical", "Critical"),
                        ],
                        default="medium",
                        max_length=16,
                    ),
                ),
                ("agent_reply", models.TextField(blank=True, default="")),
                (
                    "assistant_status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("completed", "Completed"),
                            ("unavailable", "Unavailable"),
                            ("invalid_response", "Invalid Response"),
                            ("not_run", "Not Run"),
                        ],
                        default="pending",
                        max_length=24,
                    ),
                ),
                ("assistant_suggestion", models.JSONField(blank=True, null=True)),
                ("assistant_prompt_version", models.CharField(blank=True, default="", max_length=32)),
                ("assistant_provider", models.CharField(blank=True, default="", max_length=32)),
                ("assistant_model", models.CharField(blank=True, default="", max_length=64)),
                ("assistant_error", models.TextField(blank=True, default="")),
                ("prompt_injection_detected", models.BooleanField(default=False)),
                ("guardrail_warnings", models.JSONField(blank=True, default=list)),
                ("suggestion_edited_by_agent", models.BooleanField(default=False)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("received", "Received"),
                            ("triaged", "Triaged"),
                            ("pending_second_approval", "Pending 2nd Approval (Manager)"),
                            ("approved", "Approved"),
                            ("rejected", "Rejected"),
                            ("paid", "Paid"),
                            ("failed", "Failed"),
                            ("uncertain", "Uncertain (Needs Reconciliation)"),
                        ],
                        db_index=True,
                        default="received",
                        max_length=32,
                    ),
                ),
                ("requires_second_approval", models.BooleanField(default=False)),
                ("first_approved_at", models.DateTimeField(blank=True, null=True)),
                ("second_approved_at", models.DateTimeField(blank=True, null=True)),
                ("rejected_at", models.DateTimeField(blank=True, null=True)),
                ("rejection_reason", models.TextField(blank=True, default="")),
                ("idempotency_key", models.CharField(blank=True, max_length=128, unique=True)),
                ("provider_reference", models.CharField(blank=True, default="", max_length=128)),
                ("payout_dispatched_at", models.DateTimeField(blank=True, null=True)),
                ("paid_at", models.DateTimeField(blank=True, null=True)),
                ("last_payout_error", models.TextField(blank=True, default="")),
                ("version", models.PositiveIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "first_approved_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="first_approvals",
                        to="refunds.agent",
                    ),
                ),
                (
                    "order",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="refund_requests",
                        to="refunds.order",
                    ),
                ),
                (
                    "rejected_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="rejections",
                        to="refunds.agent",
                    ),
                ),
                (
                    "second_approved_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="second_approvals",
                        to="refunds.agent",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at"],
                "constraints": [
                    models.CheckConstraint(
                        condition=Q(amount__isnull=True) | Q(amount__gt=Decimal("0.00")),
                        name="refund_amount_positive_if_set",
                    ),
                    models.CheckConstraint(
                        condition=(
                            Q(first_approved_by__isnull=True)
                            | Q(second_approved_by__isnull=True)
                            | ~Q(first_approved_by=F("second_approved_by"))
                        ),
                        name="refund_distinct_dual_approvers",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="PayoutAttempt",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("attempt_number", models.PositiveIntegerField()),
                ("idempotency_key", models.CharField(max_length=128)),
                (
                    "outcome",
                    models.CharField(
                        choices=[
                            ("success", "Success"),
                            ("idempotent_replay", "Idempotent Replay (Already Paid)"),
                            ("failed", "Transient Failure"),
                            ("timeout", "Timeout / Dropped Response"),
                        ],
                        max_length=32,
                    ),
                ),
                ("http_status", models.IntegerField(blank=True, null=True)),
                ("provider_reference", models.CharField(blank=True, default="", max_length=128)),
                ("error_message", models.TextField(blank=True, default="")),
                ("latency_ms", models.IntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "refund_request",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="payout_attempts",
                        to="refunds.refundrequest",
                    ),
                ),
            ],
            options={"ordering": ["attempt_number", "created_at"]},
        ),
        migrations.CreateModel(
            name="AuditLog",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("actor", models.CharField(max_length=64)),
                ("action", models.CharField(max_length=64)),
                ("details", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "refund_request",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="audit_logs",
                        to="refunds.refundrequest",
                    ),
                ),
            ],
            options={"ordering": ["created_at"]},
        ),
    ]
