export interface Agent {
  id: number;
  username: string;
  full_name: string;
  role: "agent" | "manager";
  email: string;
}

export interface OrderSummary {
  id: number;
  order_number: string;
  customer_name: string;
  customer_email: string;
  total_amount: string;
  currency: string;
  committed_refund_total: string;
  remaining_refundable_amount: string;
  created_at: string;
}

export interface PayoutAttempt {
  id: number;
  attempt_number: number;
  idempotency_key: string;
  outcome: "success" | "idempotent_replay" | "failed" | "timeout";
  http_status: number | null;
  provider_reference: string;
  error_message: string;
  latency_ms: number;
  created_at: string;
}

export interface AuditLogEntry {
  id: number;
  actor: string;
  action: string;
  details: Record<string, unknown>;
  created_at: string;
}

export type RefundStatus =
  | "received"
  | "triaged"
  | "pending_second_approval"
  | "approved"
  | "rejected"
  | "paid"
  | "failed"
  | "uncertain";

export interface RefundRequest {
  id: string;
  raw_message: string;
  requested_order_number: string;
  order: number | null;
  order_detail: OrderSummary | null;
  amount: string | null;
  currency: string;
  reason_category: string;
  urgency: "low" | "medium" | "high" | "critical";
  agent_reply: string;
  assistant_status: "pending" | "completed" | "unavailable" | "invalid_response" | "not_run";
  assistant_suggestion: Record<string, unknown> | null;
  assistant_prompt_version: string;
  assistant_provider: string;
  assistant_model: string;
  assistant_error: string;
  prompt_injection_detected: boolean;
  guardrail_warnings: string[];
  suggestion_edited_by_agent: boolean;
  status: RefundStatus;
  requires_second_approval: boolean;
  first_approved_by: number | null;
  first_approved_by_detail: Agent | null;
  first_approved_at: string | null;
  second_approved_by: number | null;
  second_approved_by_detail: Agent | null;
  second_approved_at: string | null;
  rejected_by: number | null;
  rejected_by_detail: Agent | null;
  rejected_at: string | null;
  rejection_reason: string;
  idempotency_key: string;
  provider_reference: string;
  payout_dispatched_at: string | null;
  paid_at: string | null;
  last_payout_error: string;
  version: number;
  payout_attempts: PayoutAttempt[];
  audit_logs: AuditLogEntry[];
  created_at: string;
  updated_at: string;
}

export interface DashboardSummary {
  total_requests: number;
  counts_by_status: Record<string, number>;
  paid_volume_egp: string;
  dual_approval_threshold_egp: string;
}
