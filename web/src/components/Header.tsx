import React from "react";
import type { Agent } from "../types";

interface HeaderProps {
  agents: Agent[];
  activeAgent: string;
  onChangeAgent: (username: string) => void;
  onOpenNewModal: () => void;
  lastSyncedAt: string;
}

export const Header: React.FC<HeaderProps> = ({
  agents,
  activeAgent,
  onChangeAgent,
  onOpenNewModal,
  lastSyncedAt,
}) => {
  return (
    <header className="topbar">
      <div className="brand">
        <div className="brand-mark">MM</div>
        <div>
          <h1 className="brand-title">MOVE MONEY / TRANSFER</h1>
          <p className="brand-sub">
            Refund Desk · Direct payout &le; 5,000 EGP · Dual Manager Approval &gt; 5,000 EGP
          </p>
        </div>
      </div>

      <div className="topbar-controls">
        <span className="live-pill" title={`Last auto-sync: ${lastSyncedAt}`}>
          <span className="live-dot" />
          Live Sync
        </span>

        <label className="agent-picker">
          <span>Acting as:</span>
          <select
            value={activeAgent}
            onChange={(e) => onChangeAgent(e.target.value)}
            aria-label="Active Agent"
          >
            {agents.map((a) => (
              <option key={a.username} value={a.username}>
                {a.full_name} ({a.role === "manager" ? "Manager" : "Support Agent"})
              </option>
            ))}
          </select>
        </label>

        <button type="button" className="btn btn-primary" onClick={onOpenNewModal}>
          + New Customer Message
        </button>
      </div>
    </header>
  );
};
