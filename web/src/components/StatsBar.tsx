import React from "react";
import type { DashboardSummary } from "../types";

interface StatsBarProps {
  summary: DashboardSummary | null;
}

export const StatsBar: React.FC<StatsBarProps> = ({ summary }) => {
  const counts = summary?.counts_by_status || {};
  const ready = (counts.received || 0) + (counts.triaged || 0);
  const waitingManager = counts.pending_second_approval || 0;
  const inFlight = counts.approved || 0;
  const paid = counts.paid || 0;
  const attention = (counts.failed || 0) + (counts.uncertain || 0);

  return (
    <section className="stats-grid" aria-label="Transfer summary">
      <div className="stat-card">
        <div className="stat-label">Total Transfers</div>
        <div className="stat-value">{summary?.total_requests ?? 0}</div>
        <div className="stat-sub">Threshold: {summary?.dual_approval_threshold_egp ?? "5000.00"} EGP</div>
      </div>

      <div className="stat-card">
        <div className="stat-label">Ready for Review</div>
        <div className="stat-value">{ready}</div>
        <div className="stat-sub">Received or AI-triaged</div>
      </div>

      <div className="stat-card">
        <div className="stat-label">Needs Manager (&gt;5,000)</div>
        <div className="stat-value" style={{ color: "var(--purple)" }}>
          {waitingManager}
        </div>
        <div className="stat-sub">Awaiting 2nd distinct agent</div>
      </div>

      <div className="stat-card">
        <div className="stat-label">Paid Transfers</div>
        <div className="stat-value" style={{ color: "var(--success)" }}>
          {paid}
        </div>
        <div className="stat-sub">
          {summary?.paid_volume_egp ?? "0.00"} EGP settled
          {inFlight > 0 ? ` · ${inFlight} paying now...` : ""}
        </div>
      </div>

      <div className="stat-card">
        <div className="stat-label">Failed / Uncertain</div>
        <div className="stat-value" style={{ color: attention > 0 ? "var(--danger)" : "inherit" }}>
          {attention}
        </div>
        <div className="stat-sub">Requires retry or reconciliation</div>
      </div>
    </section>
  );
};
