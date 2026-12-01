import React, { useEffect, useState } from "react";
import { api } from "../api";
import type { Agent, RefundRequest } from "../types";

interface RequestDetailProps {
  refund: RefundRequest | null;
  activeAgent: Agent | undefined;
  onUpdated: (updated: RefundRequest) => void;
}

const REASONS = [
  "damaged_item",
  "late_delivery",
  "wrong_item",
  "missing_item",
  "cancelled_order",
  "duplicate_charge",
  "quality_issue",
  "other",
];

const URGENCIES = ["low", "medium", "high", "critical"] as const;

export const RequestDetail: React.FC<RequestDetailProps> = ({
  refund,
  activeAgent,
  onUpdated,
}) => {
  const [orderNumber, setOrderNumber] = useState("");
  const [amount, setAmount] = useState("");
  const [reasonCategory, setReasonCategory] = useState("other");
  const [urgency, setUrgency] = useState<string>("medium");
  const [agentReply, setAgentReply] = useState("");
  const [rejectionReason, setRejectionReason] = useState("");
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "error" | "success"; text: string } | null>(
    null
  );

  // Sync form only when switching selected refund OR when no unsaved edits exist
  useEffect(() => {
    if (!refund) return;
    setOrderNumber(refund.requested_order_number || "");
    setAmount(refund.amount || "");
    setReasonCategory(refund.reason_category || "other");
    setUrgency(refund.urgency || "medium");
    setAgentReply(refund.agent_reply || "");
    setDirty(false);
    setFeedback(null);
    setRejectionReason("");
  }, [refund?.id]);

  useEffect(() => {
    if (!refund || dirty) return;
    setOrderNumber(refund.requested_order_number || "");
    setAmount(refund.amount || "");
    setReasonCategory(refund.reason_category || "other");
    setUrgency(refund.urgency || "medium");
    setAgentReply(refund.agent_reply || "");
  }, [refund?.version, refund?.updated_at, dirty]);

  if (!refund) {
    return (
      <main className="panel">
        <div className="detail-body" style={{ color: "var(--text-muted)" }}>
          Select a transfer request from the queue to inspect the customer message, review the AI
          suggestion, and approve or reject the transfer.
        </div>
      </main>
    );
  }

  const canEdit = refund.status === "received" || refund.status === "triaged";
  const canApprove =
    refund.status === "received" ||
    refund.status === "triaged" ||
    refund.status === "pending_second_approval";
  const canReject = canApprove;

  const isSameAsFirstApprover =
    refund.status === "pending_second_approval" &&
    refund.first_approved_by_detail?.username === activeAgent?.username;

  const handleSaveSuggestion = async () => {
    if (!activeAgent) return;
    setBusy(true);
    setFeedback(null);
    try {
      const updated = await api.updateSuggestion(refund.id, activeAgent.username, {
        order_number: orderNumber,
        amount,
        reason_category: reasonCategory,
        urgency,
        agent_reply: agentReply,
      });
      setDirty(false);
      setFeedback({ kind: "success", text: "Suggestion edits saved to core." });
      onUpdated(updated);
    } catch (err) {
      setFeedback({ kind: "error", text: (err as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const handleApprove = async () => {
    if (!activeAgent || busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      if (dirty && canEdit) {
        await api.updateSuggestion(refund.id, activeAgent.username, {
          order_number: orderNumber,
          amount,
          reason_category: reasonCategory,
          urgency,
          agent_reply: agentReply,
        });
        setDirty(false);
      }
      const updated = await api.approveRefund(refund.id, activeAgent.username);
      if (updated.status === "pending_second_approval") {
        setFeedback({
          kind: "success",
          text: "1st approval recorded (> 5,000 EGP). Switch to a different agent / Manager for 2nd approval.",
        });
      } else {
        setFeedback({
          kind: "success",
          text: "Transfer approved! Dispatched to legacy-pay — status will update live automatically.",
        });
      }
      onUpdated(updated);
    } catch (err) {
      setFeedback({ kind: "error", text: (err as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const handleReject = async () => {
    if (!activeAgent || busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      const updated = await api.rejectRefund(
        refund.id,
        activeAgent.username,
        rejectionReason || "Rejected by support agent"
      );
      setFeedback({ kind: "success", text: "Refund request rejected." });
      onUpdated(updated);
    } catch (err) {
      setFeedback({ kind: "error", text: (err as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const handleReconcile = async () => {
    if (!activeAgent || busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      const updated = await api.reconcileRefund(refund.id, activeAgent.username);
      setFeedback({
        kind: "success",
        text: `Reconciliation complete — status is now '${updated.status}'.`,
      });
      onUpdated(updated);
    } catch (err) {
      setFeedback({ kind: "error", text: (err as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const handleRetryPayout = async () => {
    if (!activeAgent || busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      const updated = await api.retryPayout(refund.id, activeAgent.username);
      setFeedback({
        kind: "success",
        text: "Retry dispatched using the same idempotency key — watching live status.",
      });
      onUpdated(updated);
    } catch (err) {
      setFeedback({ kind: "error", text: (err as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const step1Done = refund.status !== "received";
  const step2Done = Boolean(refund.first_approved_by_detail);
  const step3Done = Boolean(refund.second_approved_by_detail);
  const payoutDone = refund.status === "paid";

  const approveButtonLabel = () => {
    if (refund.status === "pending_second_approval") {
      return isSameAsFirstApprover
        ? "Switch to Different Agent / Manager for 2nd Approval"
        : "Grant 2nd Approval & Move Money (Manager Sign-off)";
    }
    if (refund.requires_second_approval) {
      return "Grant 1st Approval (Escalates >5,000 EGP to Manager)";
    }
    return "Approve & Move Money (Auto-Proceeds <=5,000 EGP)";
  };

  return (
    <main className="panel">
      <div className="panel-header">
        <div>
          <h2 className="panel-title">
            Transfer Case ·{" "}
            {refund.requested_order_number ? `Order #${refund.requested_order_number}` : "No Order"}
          </h2>
          <div className="mono" style={{ color: "var(--text-muted)", marginTop: 2 }}>
            ID: {refund.id} · Idempotency Key: {refund.idempotency_key}
          </div>
        </div>
        <span className={`badge badge-${refund.status}`}>{refund.status.replace(/_/g, " ")}</span>
      </div>

      <div className="detail-body">
        {/* Live Transfer Progress Stepper */}
        <div className="stepper" aria-label="Transfer workflow progress">
          <div className={`step-box ${step1Done ? "done" : "active"}`}>
            <div className="step-title">1. Intake & Triage</div>
            <div>
              {refund.assistant_status === "completed"
                ? `AI (${refund.assistant_provider})`
                : refund.assistant_status === "unavailable" ||
                    refund.assistant_status === "invalid_response"
                  ? "Manual fallback"
                  : "Received"}
            </div>
          </div>

          <div
            className={`step-box ${
              refund.status === "rejected"
                ? "warn"
                : step2Done
                  ? "done"
                  : canApprove
                    ? "active"
                    : ""
            }`}
          >
            <div className="step-title">
              2. {refund.requires_second_approval ? "1st Agent Approval" : "Agent Approval (Direct)"}
            </div>
            <div>
              {refund.first_approved_by_detail
                ? `${refund.first_approved_by_detail.full_name}`
                : refund.status === "rejected"
                  ? `Rejected by ${refund.rejected_by_detail?.full_name || "agent"}`
                  : refund.requires_second_approval
                    ? "Pending 1st sign-off"
                    : "Auto-proceeds <=5,000 EGP"}
            </div>
          </div>

          {refund.requires_second_approval && (
            <div
              className={`step-box ${
                step3Done
                  ? "done"
                  : refund.status === "pending_second_approval"
                    ? "active"
                    : ""
              }`}
            >
              <div className="step-title">3. Manager / 2nd Approval</div>
              <div>
                {refund.second_approved_by_detail
                  ? `${refund.second_approved_by_detail.full_name} (${refund.second_approved_by_detail.role})`
                  : "Required (> 5,000 EGP)"}
              </div>
            </div>
          )}

          <div
            className={`step-box ${
              payoutDone
                ? "done"
                : refund.status === "approved"
                  ? "active"
                  : refund.status === "failed" || refund.status === "uncertain"
                    ? "warn"
                    : ""
            }`}
          >
            <div className="step-title">
              {refund.requires_second_approval ? "4." : "3."} Legacy-Pay Settlement
            </div>
            <div>
              {refund.status === "paid"
                ? `Paid (${refund.provider_reference})`
                : refund.status === "approved"
                  ? "Transferring via legacy-pay..."
                  : refund.status === "uncertain"
                    ? "Uncertain — reconcile"
                    : refund.status === "failed"
                      ? "Failed — safe to retry"
                      : "Waiting for approval"}
            </div>
          </div>
        </div>

        {/* Security & Operational Alerts */}
        {refund.prompt_injection_detected && (
          <div className="alert alert-danger">
            <strong>Prompt Injection Detected:</strong> This customer message attempted to override
            assistant instructions. The assistant has zero authority to approve or move money, and
            core enforces exact order balance & human approval rules.
          </div>
        )}

        {(refund.assistant_status === "unavailable" ||
          refund.assistant_status === "invalid_response") && (
          <div className="alert alert-warning">
            <strong>Manual Handling Required:</strong> {refund.assistant_error || "Assistant did not return a valid suggestion."} You can enter the transfer fields manually on the right and approve or reject normally.
          </div>
        )}

        {refund.guardrail_warnings.length > 0 && (
          <div className="alert alert-warning">
            <strong>Guardrail Warnings:</strong>
            <ul style={{ margin: "6px 0 0 18px", padding: 0 }}>
              {refund.guardrail_warnings.map((w, idx) => (
                <li key={idx}>{w}</li>
              ))}
            </ul>
          </div>
        )}

        {feedback && (
          <div className={`alert ${feedback.kind === "error" ? "alert-danger" : "alert-success"}`}>
            {feedback.text}
          </div>
        )}

        {/* Side-by-Side: Customer Message vs Clearly Marked Editable Assistant Suggestion */}
        <div className="side-by-side">
          <div className="card">
            <div className="card-title-row">
              <strong>Customer Message (Raw Untrusted Input)</strong>
              <span className="badge badge-received">Source Message</span>
            </div>
            <div className="message-bubble" dir="auto">
              {refund.raw_message}
            </div>

            <strong style={{ fontSize: 13 }}>Order Financial Ledger (PostgreSQL)</strong>
            {refund.order_detail ? (
              <>
                <div style={{ fontSize: 12.5, color: "var(--text-muted)", marginTop: 4 }}>
                  Order #{refund.order_detail.order_number} · {refund.order_detail.customer_name} (
                  {refund.order_detail.customer_email})
                </div>
                <div className="ledger-grid">
                  <div className="ledger-cell">
                    <span>Customer Paid</span>
                    <strong>
                      {refund.order_detail.total_amount} {refund.order_detail.currency}
                    </strong>
                  </div>
                  <div className="ledger-cell">
                    <span>Already Refunded</span>
                    <strong>
                      {refund.order_detail.committed_refund_total} {refund.order_detail.currency}
                    </strong>
                  </div>
                  <div className="ledger-cell">
                    <span>Remaining Balance</span>
                    <strong style={{ color: "var(--success)" }}>
                      {refund.order_detail.remaining_refundable_amount}{" "}
                      {refund.order_detail.currency}
                    </strong>
                  </div>
                </div>
              </>
            ) : (
              <div style={{ fontSize: 13, color: "var(--warning)", marginTop: 6 }}>
                No matching order linked yet. Enter a valid order number in the panel on the right.
              </div>
            )}
          </div>

          <div className="card card-ai">
            <div className="card-title-row">
              <strong>Assistant Suggestion (Editable Draft)</strong>
              <span className="badge badge-ai">
                AI Suggestion · {refund.suggestion_edited_by_agent ? "Edited by Agent" : "Unverified"}
              </span>
            </div>
            {refund.assistant_provider && (
              <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginBottom: 10 }}>
                Provider: <code>{refund.assistant_provider}</code> · Model:{" "}
                <code>{refund.assistant_model}</code> · Prompt:{" "}
                <code>{refund.assistant_prompt_version}</code>
              </div>
            )}

            <div className="form-grid">
              <div className="field">
                <label htmlFor="order-input">Order Number</label>
                <input
                  id="order-input"
                  value={orderNumber}
                  disabled={!canEdit}
                  onChange={(e) => {
                    setOrderNumber(e.target.value);
                    setDirty(true);
                  }}
                  placeholder="e.g. 1001"
                />
              </div>

              <div className="field">
                <label htmlFor="amount-input">Refund Amount (EGP, exact decimal)</label>
                <input
                  id="amount-input"
                  value={amount}
                  disabled={!canEdit}
                  onChange={(e) => {
                    setAmount(e.target.value);
                    setDirty(true);
                  }}
                  placeholder="e.g. 33.33"
                />
              </div>

              <div className="field">
                <label htmlFor="reason-select">Reason Category</label>
                <select
                  id="reason-select"
                  value={reasonCategory}
                  disabled={!canEdit}
                  onChange={(e) => {
                    setReasonCategory(e.target.value);
                    setDirty(true);
                  }}
                >
                  {REASONS.map((r) => (
                    <option key={r} value={r}>
                      {r.replace(/_/g, " ")}
                    </option>
                  ))}
                </select>
              </div>

              <div className="field">
                <label htmlFor="urgency-select">Urgency</label>
                <select
                  id="urgency-select"
                  value={urgency}
                  disabled={!canEdit}
                  onChange={(e) => {
                    setUrgency(e.target.value);
                    setDirty(true);
                  }}
                >
                  {URGENCIES.map((u) => (
                    <option key={u} value={u}>
                      {u}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="field">
              <label htmlFor="reply-input">Suggested Reply to Customer</label>
              <textarea
                id="reply-input"
                dir="auto"
                value={agentReply}
                disabled={!canEdit}
                onChange={(e) => {
                  setAgentReply(e.target.value);
                  setDirty(true);
                }}
              />
            </div>

            {canEdit && (
              <div style={{ display: "flex", justifyContent: "flex-end" }}>
                <button
                  type="button"
                  className="btn btn-outline"
                  disabled={busy || !dirty}
                  onClick={handleSaveSuggestion}
                >
                  Save Suggestion Edits
                </button>
              </div>
            )}
          </div>
        </div>

        {/* Decision & Recovery Actions */}
        <div className="actions-bar">
          <div className="actions-group">
            {canApprove && (
              <button
                type="button"
                className="btn btn-success"
                disabled={busy || isSameAsFirstApprover}
                onClick={handleApprove}
              >
                {busy ? "Processing..." : approveButtonLabel()}
              </button>
            )}

            {refund.status === "uncertain" && (
              <button
                type="button"
                className="btn btn-warning"
                disabled={busy}
                onClick={handleReconcile}
              >
                Reconcile Outcome with Legacy-Pay
              </button>
            )}

            {refund.status === "failed" && (
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={handleRetryPayout}
              >
                Retry Payout (Same Idempotency Key)
              </button>
            )}
          </div>

          {canReject && (
            <div className="actions-group">
              <input
                value={rejectionReason}
                onChange={(e) => setRejectionReason(e.target.value)}
                placeholder="Rejection reason (optional)"
                style={{
                  border: "1px solid #cbd5e1",
                  borderRadius: 7,
                  padding: "7px 10px",
                  fontSize: 13,
                }}
              />
              <button
                type="button"
                className="btn btn-danger"
                disabled={busy}
                onClick={handleReject}
              >
                Reject
              </button>
            </div>
          )}
        </div>

        {/* Payout Attempts Table (Idempotency Proof) */}
        {refund.payout_attempts.length > 0 && (
          <div className="card">
            <strong style={{ display: "block", marginBottom: 8 }}>
              Legacy-Pay Payout Attempts (Idempotency Audit)
            </strong>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Outcome</th>
                    <th>HTTP</th>
                    <th>Idempotency Key</th>
                    <th>Provider Ref</th>
                    <th>Latency</th>
                    <th>Details</th>
                  </tr>
                </thead>
                <tbody>
                  {refund.payout_attempts.map((a) => (
                    <tr key={a.id}>
                      <td>{a.attempt_number}</td>
                      <td>
                        <span
                          className={`badge ${
                            a.outcome === "success" || a.outcome === "idempotent_replay"
                              ? "badge-paid"
                              : a.outcome === "timeout"
                                ? "badge-uncertain"
                                : "badge-failed"
                          }`}
                        >
                          {a.outcome.replace(/_/g, " ")}
                        </span>
                      </td>
                      <td>{a.http_status ?? "timeout"}</td>
                      <td className="mono">{a.idempotency_key}</td>
                      <td className="mono">{a.provider_reference || "—"}</td>
                      <td>{a.latency_ms} ms</td>
                      <td>{a.error_message || "Settled once"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* Chronological Audit Log */}
        <div className="card">
          <strong style={{ display: "block", marginBottom: 8 }}>Activity & Audit Log</strong>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Time (UTC)</th>
                  <th>Actor</th>
                  <th>Action</th>
                  <th>Details</th>
                </tr>
              </thead>
              <tbody>
                {refund.audit_logs.map((log) => (
                  <tr key={log.id}>
                    <td className="mono">{new Date(log.created_at).toLocaleTimeString()}</td>
                    <td>{log.actor}</td>
                    <td>
                      <code>{log.action}</code>
                    </td>
                    <td className="mono">{JSON.stringify(log.details)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </main>
  );
};
