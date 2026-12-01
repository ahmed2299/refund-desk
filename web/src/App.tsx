import React, { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { Header } from "./components/Header";
import { NewRequestModal } from "./components/NewRequestModal";
import { RequestDetail } from "./components/RequestDetail";
import { RequestQueue, type QueueFilter } from "./components/RequestQueue";
import { StatsBar } from "./components/StatsBar";
import type { Agent, DashboardSummary, RefundRequest } from "./types";

export const App: React.FC = () => {
  const [agents, setAgents] = useState<Agent[]>([]);
  const [activeAgentUsername, setActiveAgentUsername] = useState<string>("maya");
  const [requests, setRequests] = useState<RefundRequest[]>([]);
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [filter, setFilter] = useState<QueueFilter>("all");
  const [showNewModal, setShowNewModal] = useState(false);
  const [lastSyncedAt, setLastSyncedAt] = useState<string>("connecting...");
  const [loadError, setLoadError] = useState<string | null>(null);

  const syncData = useCallback(async () => {
    try {
      const [refundList, dashSummary] = await Promise.all([api.getRefunds(), api.getSummary()]);
      setRequests(refundList);
      setSummary(dashSummary);
      setLoadError(null);
      setLastSyncedAt(new Date().toLocaleTimeString());
      setSelectedId((prev) => prev ?? refundList[0]?.id ?? null);
    } catch (err) {
      setLoadError((err as Error).message);
    }
  }, []);

  // Load agents + initial queue once
  useEffect(() => {
    api
      .getAgents()
      .then((list) => {
        setAgents(list);
        if (list.length > 0) {
          setActiveAgentUsername((curr) =>
            list.some((a) => a.username === curr) ? curr : list[0].username
          );
        }
      })
      .catch((err) => setLoadError((err as Error).message));

    syncData();
  }, [syncData]);

  // Automatic live polling (status updates by itself, zero page refresh needed)
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        syncData();
      }
    }, 2000);
    return () => window.clearInterval(timer);
  }, [syncData]);

  const activeAgent = agents.find((a) => a.username === activeAgentUsername);
  const selectedRefund = requests.find((r) => r.id === selectedId) || null;

  const handleRefundUpdated = (updated: RefundRequest) => {
    setRequests((prev) => prev.map((r) => (r.id === updated.id ? updated : r)));
    syncData();
  };

  const handleRefundCreated = (created: RefundRequest) => {
    setRequests((prev) => [created, ...prev]);
    setSelectedId(created.id);
    syncData();
  };

  return (
    <div className="app-shell">
      <Header
        agents={agents}
        activeAgent={activeAgentUsername}
        onChangeAgent={setActiveAgentUsername}
        onOpenNewModal={() => setShowNewModal(true)}
        lastSyncedAt={lastSyncedAt}
      />

      <div className="main-container">
        {loadError && (
          <div className="alert alert-danger" style={{ marginBottom: 14 }}>
            Could not reach core API: {loadError}
          </div>
        )}

        <StatsBar summary={summary} />

        <div className="workspace-grid">
          <RequestQueue
            requests={requests}
            selectedId={selectedId}
            filter={filter}
            onSelect={setSelectedId}
            onChangeFilter={setFilter}
          />

          <RequestDetail
            refund={selectedRefund}
            activeAgent={activeAgent}
            onUpdated={handleRefundUpdated}
          />
        </div>
      </div>

      {showNewModal && (
        <NewRequestModal
          onClose={() => setShowNewModal(false)}
          onCreated={handleRefundCreated}
        />
      )}
    </div>
  );
};

export default App;
