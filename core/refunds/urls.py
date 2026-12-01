from django.urls import path

from .views import (
    AgentListView,
    DashboardSummaryView,
    HealthView,
    OrderListCreateView,
    RefundApproveView,
    RefundDetailView,
    RefundListCreateView,
    RefundReconcileView,
    RefundRejectView,
    RefundRetryPayoutView,
)

urlpatterns = [
    path("health/", HealthView.as_view(), name="health"),
    path("agents/", AgentListView.as_view(), name="agent-list"),
    path("orders/", OrderListCreateView.as_view(), name="order-list"),
    path("dashboard/summary/", DashboardSummaryView.as_view(), name="dashboard-summary"),
    path("refunds/", RefundListCreateView.as_view(), name="refund-list-create"),
    path("refunds/<uuid:refund_id>/", RefundDetailView.as_view(), name="refund-detail"),
    path("refunds/<uuid:refund_id>/approve/", RefundApproveView.as_view(), name="refund-approve"),
    path("refunds/<uuid:refund_id>/reject/", RefundRejectView.as_view(), name="refund-reject"),
    path(
        "refunds/<uuid:refund_id>/reconcile/",
        RefundReconcileView.as_view(),
        name="refund-reconcile",
    ),
    path(
        "refunds/<uuid:refund_id>/retry-payout/",
        RefundRetryPayoutView.as_view(),
        name="refund-retry-payout",
    ),
]
