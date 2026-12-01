import type { Agent, DashboardSummary, OrderSummary, RefundRequest } from "./types";

const API_BASE = import.meta.env.VITE_API_BASE || "/api";

async function apiFetch<T>(
  path: string,
  options: RequestInit = {},
  agentUsername?: string
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string> | undefined),
  };
  if (agentUsername) {
    headers["X-Agent-Username"] = agentUsername;
  }

  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  });

  const text = await response.text();
  const data = text ? JSON.parse(text) : null;

  if (!response.ok) {
    const message =
      (data && (data.detail || data.error)) || `Request failed with HTTP ${response.status}`;
    throw new Error(message);
  }
  return data as T;
}

export const api = {
  getAgents: () => apiFetch<Agent[]>("/agents/"),
  getOrders: () => apiFetch<OrderSummary[]>("/orders/"),
  getSummary: () => apiFetch<DashboardSummary>("/dashboard/summary/"),
  getRefunds: () => apiFetch<RefundRequest[]>("/refunds/"),
  getRefund: (id: string) => apiFetch<RefundRequest>(`/refunds/${id}/`),

  createRefund: (payload: {
    raw_message: string;
    order_number?: string;
    amount?: string;
    run_assistant?: boolean;
  }) =>
    apiFetch<RefundRequest>("/refunds/", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateSuggestion: (
    id: string,
    agentUsername: string,
    payload: {
      order_number: string;
      amount: string;
      reason_category: string;
      urgency: string;
      agent_reply: string;
    }
  ) =>
    apiFetch<RefundRequest>(
      `/refunds/${id}/`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      },
      agentUsername
    ),

  approveRefund: (id: string, agentUsername: string) =>
    apiFetch<RefundRequest>(
      `/refunds/${id}/approve/`,
      {
        method: "POST",
        body: JSON.stringify({}),
      },
      agentUsername
    ),

  rejectRefund: (id: string, agentUsername: string, reason: string) =>
    apiFetch<RefundRequest>(
      `/refunds/${id}/reject/`,
      {
        method: "POST",
        body: JSON.stringify({ reason }),
      },
      agentUsername
    ),

  reconcileRefund: (id: string, agentUsername: string) =>
    apiFetch<RefundRequest>(
      `/refunds/${id}/reconcile/`,
      {
        method: "POST",
        body: JSON.stringify({}),
      },
      agentUsername
    ),

  retryPayout: (id: string, agentUsername: string) =>
    apiFetch<RefundRequest>(
      `/refunds/${id}/retry-payout/`,
      {
        method: "POST",
        body: JSON.stringify({}),
      },
      agentUsername
    ),
};
