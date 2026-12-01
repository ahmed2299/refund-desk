"""DRF serializers exposing exact decimal strings, order ledger summaries, and audit logs."""

from __future__ import annotations

from rest_framework import serializers

from .models import Agent, AuditLog, Order, PayoutAttempt, RefundRequest


class AgentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Agent
        fields = ["id", "username", "full_name", "role", "email"]


class OrderSummarySerializer(serializers.ModelSerializer):
    committed_refund_total = serializers.SerializerMethodField()
    remaining_refundable_amount = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = [
            "id",
            "order_number",
            "customer_name",
            "customer_email",
            "total_amount",
            "currency",
            "committed_refund_total",
            "remaining_refundable_amount",
            "created_at",
        ]

    def get_committed_refund_total(self, obj: Order) -> str:
        return f"{obj.committed_refund_total():.2f}"

    def get_remaining_refundable_amount(self, obj: Order) -> str:
        return f"{obj.remaining_refundable_amount():.2f}"


class PayoutAttemptSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayoutAttempt
        fields = [
            "id",
            "attempt_number",
            "idempotency_key",
            "outcome",
            "http_status",
            "provider_reference",
            "error_message",
            "latency_ms",
            "created_at",
        ]


class AuditLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditLog
        fields = ["id", "actor", "action", "details", "created_at"]


class RefundRequestSerializer(serializers.ModelSerializer):
    order_detail = OrderSummarySerializer(source="order", read_only=True)
    first_approved_by_detail = AgentSerializer(source="first_approved_by", read_only=True)
    second_approved_by_detail = AgentSerializer(source="second_approved_by", read_only=True)
    rejected_by_detail = AgentSerializer(source="rejected_by", read_only=True)
    payout_attempts = PayoutAttemptSerializer(many=True, read_only=True)
    audit_logs = AuditLogSerializer(many=True, read_only=True)

    class Meta:
        model = RefundRequest
        fields = [
            "id",
            "raw_message",
            "requested_order_number",
            "order",
            "order_detail",
            "amount",
            "currency",
            "reason_category",
            "urgency",
            "agent_reply",
            "assistant_status",
            "assistant_suggestion",
            "assistant_prompt_version",
            "assistant_provider",
            "assistant_model",
            "assistant_error",
            "prompt_injection_detected",
            "guardrail_warnings",
            "suggestion_edited_by_agent",
            "status",
            "requires_second_approval",
            "first_approved_by",
            "first_approved_by_detail",
            "first_approved_at",
            "second_approved_by",
            "second_approved_by_detail",
            "second_approved_at",
            "rejected_by",
            "rejected_by_detail",
            "rejected_at",
            "rejection_reason",
            "idempotency_key",
            "provider_reference",
            "payout_dispatched_at",
            "paid_at",
            "last_payout_error",
            "version",
            "payout_attempts",
            "audit_logs",
            "created_at",
            "updated_at",
        ]
