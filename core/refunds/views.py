"""REST API views for Move Money / Transfer (Refund Desk) core service."""

from __future__ import annotations

import uuid
from decimal import Decimal

from django.conf import settings
from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Agent, Order, RefundRequest
from .serializers import AgentSerializer, OrderSummarySerializer, RefundRequestSerializer
from .services import (
    ConflictError,
    DomainValidationError,
    approve_refund,
    intake_customer_message,
    reconcile_uncertain_refund,
    reject_refund,
    retry_failed_payout,
    update_refund_suggestion,
)


def _resolve_agent(request: Request) -> Agent:
    username = (
        request.headers.get("X-Agent-Username")
        or request.data.get("agent_username")
        or ""
    ).strip()
    if not username:
        raise DomainValidationError(
            "Agent identity is required (provide X-Agent-Username header or agent_username)."
        )
    agent = Agent.objects.filter(username=username).first()
    if agent is None:
        raise DomainValidationError(f"Unknown agent '{username}'.")
    return agent


class HealthView(APIView):
    def get(self, request: Request) -> Response:
        return Response(
            {
                "status": "ok",
                "service": "core",
                "dual_approval_threshold_egp": f"{settings.DUAL_APPROVAL_THRESHOLD_EGP:.2f}",
            }
        )


class AgentListView(APIView):
    def get(self, request: Request) -> Response:
        agents = Agent.objects.all()
        return Response(AgentSerializer(agents, many=True).data)


class OrderListCreateView(APIView):
    def get(self, request: Request) -> Response:
        orders = Order.objects.all()
        return Response(OrderSummarySerializer(orders, many=True).data)


class DashboardSummaryView(APIView):
    def get(self, request: Request) -> Response:
        counts = dict(
            RefundRequest.objects.values("status")
            .annotate(total=Count("id"))
            .values_list("status", "total")
        )
        paid_volume = (
            RefundRequest.objects.filter(status=RefundRequest.STATUS_PAID).aggregate(
                total=Sum("amount")
            )["total"]
            or Decimal("0.00")
        )
        return Response(
            {
                "total_requests": sum(counts.values()),
                "counts_by_status": counts,
                "paid_volume_egp": f"{paid_volume:.2f}",
                "dual_approval_threshold_egp": f"{settings.DUAL_APPROVAL_THRESHOLD_EGP:.2f}",
            }
        )


class RefundListCreateView(APIView):
    def get(self, request: Request) -> Response:
        qs = (
            RefundRequest.objects.select_related(
                "order", "first_approved_by", "second_approved_by", "rejected_by"
            )
            .prefetch_related("payout_attempts", "audit_logs")
            .all()
        )
        status_filter = request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        order_filter = request.query_params.get("order_number")
        if order_filter:
            qs = qs.filter(requested_order_number=order_filter)
        return Response(RefundRequestSerializer(qs, many=True).data)

    def post(self, request: Request) -> Response:
        raw_message = request.data.get("raw_message") or request.data.get("message") or ""
        order_number = request.data.get("order_number")
        amount = request.data.get("amount")
        reason_category = request.data.get("reason_category")
        urgency = request.data.get("urgency")
        run_assistant = request.data.get("run_assistant", True)
        if isinstance(run_assistant, str):
            run_assistant = run_assistant.strip().lower() not in {"0", "false", "no"}

        extra_headers = {}
        if request.headers.get("X-Simulate-Broken-Json"):
            extra_headers["X-Simulate-Broken-Json"] = request.headers["X-Simulate-Broken-Json"]

        try:
            refund = intake_customer_message(
                raw_message=raw_message,
                order_number=order_number,
                amount=amount,
                reason_category=reason_category,
                urgency=urgency,
                run_assistant=bool(run_assistant),
                assistant_extra_headers=extra_headers or None,
            )
        except DomainValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        refund = (
            RefundRequest.objects.select_related(
                "order", "first_approved_by", "second_approved_by", "rejected_by"
            )
            .prefetch_related("payout_attempts", "audit_logs")
            .get(pk=refund.pk)
        )
        return Response(RefundRequestSerializer(refund).data, status=status.HTTP_201_CREATED)


class RefundDetailView(APIView):
    def get(self, request: Request, refund_id: uuid.UUID) -> Response:
        refund = get_object_or_404(
            RefundRequest.objects.select_related(
                "order", "first_approved_by", "second_approved_by", "rejected_by"
            ).prefetch_related("payout_attempts", "audit_logs"),
            pk=refund_id,
        )
        return Response(RefundRequestSerializer(refund).data)

    def patch(self, request: Request, refund_id: uuid.UUID) -> Response:
        get_object_or_404(RefundRequest, pk=refund_id)
        try:
            agent = _resolve_agent(request)
            refund = update_refund_suggestion(
                refund_id=refund_id,
                agent=agent,
                data=request.data,
            )
        except DomainValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        refund = (
            RefundRequest.objects.select_related(
                "order", "first_approved_by", "second_approved_by", "rejected_by"
            )
            .prefetch_related("payout_attempts", "audit_logs")
            .get(pk=refund.pk)
        )
        return Response(RefundRequestSerializer(refund).data)


class RefundApproveView(APIView):
    def post(self, request: Request, refund_id: uuid.UUID) -> Response:
        get_object_or_404(RefundRequest, pk=refund_id)
        sync_mode = request.query_params.get("sync", "").lower() in {"1", "true"}
        try:
            agent = _resolve_agent(request)
            refund, payout_triggered = approve_refund(
                refund_id=refund_id,
                agent=agent,
                dispatch_async=not sync_mode,
            )
        except DomainValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except ConflictError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)

        refund = (
            RefundRequest.objects.select_related(
                "order", "first_approved_by", "second_approved_by", "rejected_by"
            )
            .prefetch_related("payout_attempts", "audit_logs")
            .get(pk=refund.pk)
        )
        data = RefundRequestSerializer(refund).data
        data["payout_triggered"] = payout_triggered
        return Response(data, status=status.HTTP_200_OK)


class RefundRejectView(APIView):
    def post(self, request: Request, refund_id: uuid.UUID) -> Response:
        get_object_or_404(RefundRequest, pk=refund_id)
        try:
            agent = _resolve_agent(request)
            refund = reject_refund(
                refund_id=refund_id,
                agent=agent,
                reason=request.data.get("reason", ""),
            )
        except DomainValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except ConflictError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)

        refund = (
            RefundRequest.objects.select_related(
                "order", "first_approved_by", "second_approved_by", "rejected_by"
            )
            .prefetch_related("payout_attempts", "audit_logs")
            .get(pk=refund.pk)
        )
        return Response(RefundRequestSerializer(refund).data, status=status.HTTP_200_OK)


class RefundReconcileView(APIView):
    def post(self, request: Request, refund_id: uuid.UUID) -> Response:
        get_object_or_404(RefundRequest, pk=refund_id)
        try:
            agent = _resolve_agent(request)
            refund = reconcile_uncertain_refund(refund_id=refund_id, agent=agent)
        except DomainValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        refund = (
            RefundRequest.objects.select_related(
                "order", "first_approved_by", "second_approved_by", "rejected_by"
            )
            .prefetch_related("payout_attempts", "audit_logs")
            .get(pk=refund.pk)
        )
        return Response(RefundRequestSerializer(refund).data, status=status.HTTP_200_OK)


class RefundRetryPayoutView(APIView):
    def post(self, request: Request, refund_id: uuid.UUID) -> Response:
        get_object_or_404(RefundRequest, pk=refund_id)
        sync_mode = request.query_params.get("sync", "").lower() in {"1", "true"}
        try:
            agent = _resolve_agent(request)
            refund = retry_failed_payout(
                refund_id=refund_id,
                agent=agent,
                dispatch_async=not sync_mode,
            )
        except DomainValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        refund = (
            RefundRequest.objects.select_related(
                "order", "first_approved_by", "second_approved_by", "rejected_by"
            )
            .prefetch_related("payout_attempts", "audit_logs")
            .get(pk=refund.pk)
        )
        return Response(RefundRequestSerializer(refund).data, status=status.HTTP_200_OK)
