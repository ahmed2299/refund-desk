import React from "react";
import type { RefundRequest } from "../types";

export type QueueFilter = "all" | "action" | "manager" | "paid" | "issues";

interface RequestQueueProps {
  requests: RefundRequest[];
  selectedId: string | null;
  filter: QueueFilter;
  onSelect: (id: string) => void;
  onChangeFilter: (filter: QueueFilter) => void;
}

const STATUS_LABELS: Record<string, string> = {
  received: "Received",
  triaged: "Triaged",
  pending_second_approval: "Needs Manager 2nd Approval",
  approved: "Approved · Paying...",
  paid: "Paid",
  rejected: "Rejected",
  failed: "Failed",
  uncertain: "Uncertain",
};

export const RequestQueue: React.FC<RequestQueueProps> = ({
  requests,
  selectedId,
  filter,
  onSelect,
  onChangeFilter,
}) => {
  const filtered = requests.filter((r) => {
    if (filter === "action") return r.status === "received" || r.status === "triaged";
    if (filter === "manager") return r.status === "pending_second_approval";
    if (filter === "paid") return r.status === "paid" || r.status === "approved";
    if (filter === "issues")
      return r.status === "failed" || r.status === "uncertain" || r.prompt_injection_detected;
    return true;
  });

  return (
    <aside className="panel">
      <div className="panel-header">
        <h2 className="panel-title">Transfer Queue ({filtered.length})</h2>
      </div>

      <div className="filter-tabs" role="tablist">
        {(
          [
            ["all", "All"],
            ["action", "Review"],
            ["manager", "Manager >5k"],
            ["paid", "Paid"],
            ["issues", "Alerts"],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            className={`filter-tab ${filter === key ? "active" : ""}`}
            onClick={() => onChangeFilter(key)}
          >
            {label}
          </button>
        ))}
      </div>

      <div className="queue-list">
        {filtered.length === 0 ? (
          <div style={{ padding: 20, color: "var(--text-muted)", fontSize: 13 }}>
            No transfer requests match this filter.
          </div>
        ) : (
          filtered.map((item) => {
            const isSelected = item.id === selectedId;
            return (
              <button
                key={item.id}
                type="button"
                className={`queue-item ${isSelected ? "selected" : ""}`}
                onClick={() => onSelect(item.id)}
              >
                <div className="queue-row">
                  <strong>
                    {item.requested_order_number ? `Order #${item.requested_order_number}` : "Unmatched Order"}
                  </strong>
                  <span style={{ fontWeight: 700, fontSize: 13 }}>
                    {item.amount ? `${item.amount} ${item.currency}` : "Amount TBD"}
                  </span>
                </div>

                <div className="queue-msg" dir="auto">
                  {item.raw_message}
                </div>

                <div className="queue-row" style={{ flexWrap: "wrap", gap: 5 }}>
                  <span className={`badge badge-${item.status}`}>
                    {STATUS_LABELS[item.status] || item.status}
                  </span>

                  {item.requires_second_approval ? (
                    <span className="badge badge-manager">2-Step (&gt;5k)</span>
                  ) : item.amount ? (
                    <span className="badge badge-direct">Direct (&le;5k)</span>
                  ) : null}

                  {item.prompt_injection_detected && (
                    <span className="badge badge-danger">Injection Alert</span>
                  )}

                  {(item.assistant_status === "unavailable" ||
                    item.assistant_status === "invalid_response") && (
                    <span className="badge badge-warning">Manual Triage</span>
                  )}
                </div>
              </button>
            );
          })
        )}
      </div>
    </aside>
  );
};
