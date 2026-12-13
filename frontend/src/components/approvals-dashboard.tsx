"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  decideApproval,
  getApprovalQueue,
  type ApprovalQueueItem,
} from "@/lib/api";

type Feedback = { status: string; action: string; result: string };

function formatDate(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Unknown date";
  return new Intl.DateTimeFormat("en", {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(date);
}

export default function ApprovalsDashboard() {
  const [items, setItems] = useState<ApprovalQueueItem[]>([]);
  const [total, setTotal] = useState(0);
  const [actor, setActor] = useState("");
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [decisionError, setDecisionError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<Feedback | null>(null);

  const loadQueue = useCallback(() => getApprovalQueue(), []);

  const refresh = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await loadQueue();
      setItems(result.items);
      setTotal(result.total);
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "Pending approvals could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [loadQueue]);

  useEffect(() => {
    let active = true;
    loadQueue()
      .then((result) => {
        if (!active) return;
        setItems(result.items);
        setTotal(result.total);
      })
      .catch((loadError) => {
        if (!active) return;
        setError(loadError instanceof Error ? loadError.message : "Pending approvals could not be loaded.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [loadQueue]);

  const decide = async (item: ApprovalQueueItem, decision: "approve" | "reject") => {
    if (!item.action || !item.incident || item.approval.status !== "pending") return;
    if (item.action.status !== "pending_approval" || item.action.decision !== "PENDING_APPROVAL") return;
    if (!actor.trim()) {
      setDecisionError("Enter your name or operator ID before recording a decision.");
      return;
    }
    const actionDescription = `${decision.toUpperCase()} ${item.action.action_type} for ${item.incident.title}`;
    const confirmation = decision === "approve"
      ? `${actionDescription}? The existing safety service will record and simulate this approved action.`
      : `${actionDescription}? This will reject the pending simulated action.`;
    if (!window.confirm(confirmation)) return;

    setBusyId(item.approval.id);
    setDecisionError(null);
    setFeedback(null);
    try {
      const result = await decideApproval(
        item.approval.id,
        decision,
        actor.trim(),
        notes[item.approval.id]?.trim() ?? "",
      );
      setFeedback({
        status: result.approval.status,
        action: result.recovery_action.action_type,
        result: result.recovery_action.result,
      });
      await refresh();
    } catch (decisionFailure) {
      setDecisionError(
        decisionFailure instanceof Error
          ? decisionFailure.message
          : "The approval decision could not be recorded.",
      );
      await refresh();
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="dashboard-shell">
      <aside className="sidebar">
        <Link className="brand" href="/" aria-label="RE:ACT overview"><span className="brand-mark">R</span><span><strong>RE:ACT</strong><small>OPERATIONS</small></span></Link>
        <div className="sidebar-label">WORKSPACE</div>
        <nav className="sidebar-nav" aria-label="Dashboard sections">
          <Link className="nav-item" href="/#overview"><span aria-hidden="true">◈</span> Overview</Link>
          <Link className="nav-item" href="/#incidents"><span aria-hidden="true">▤</span> Incidents</Link>
          <Link className="nav-item nav-item--active" href="/approvals" aria-current="page"><span aria-hidden="true">✓</span> Approvals</Link>
          <Link className="nav-item" href="/audit"><span aria-hidden="true">≋</span> Safety audit</Link>
        </nav>
        <div className="sidebar-bottom"><span className="connection-dot connection-dot--connected" /><span><strong>Local simulation</strong><small>RE:ACT workspace</small></span></div>
      </aside>

      <div className="dashboard-main">
        <header className="topbar"><div className="breadcrumb"><Link href="/">RE:ACT</Link> <span>/</span> Approvals</div><div className="environment-tag"><span /> LOCAL ENVIRONMENT</div></header>
        <main className="page-content">
          <section className="page-heading">
            <div><div className="eyebrow">HUMAN REVIEW</div><h1>Approval queue</h1><p>Review the proposed simulated action before deciding. Nothing is approved automatically.</p></div>
            <button className="button button--secondary" onClick={() => void refresh()} disabled={loading}>{loading ? "Refreshing…" : "Refresh queue"}</button>
          </section>

          <section className="operator-panel">
            <label htmlFor="approval-actor">Operator name or ID</label>
            <input id="approval-actor" value={actor} onChange={(event) => setActor(event.target.value)} maxLength={100} placeholder="Enter who is reviewing" />
            <p>This value is recorded with the approval or rejection for audit history.</p>
          </section>

          {error && <div className="error-banner" role="alert"><div><strong>Could not load approvals</strong><p>{error}</p></div><button className="button button--small" onClick={() => void refresh()} disabled={loading}>Retry</button></div>}
          {decisionError && <div className="error-banner" role="alert"><div><strong>Decision not recorded</strong><p>{decisionError}</p></div><button className="button button--small" onClick={() => setDecisionError(null)}>Dismiss</button></div>}
          {feedback && <div className="run-result run-result--success" role="status"><div><strong>{feedback.status === "approved" ? "Approval recorded" : "Action rejected"}: {feedback.action}</strong><p>{feedback.result || "The decision was saved."}</p></div></div>}

          <section className="approval-list" aria-label="Pending approval requests">
            <div className="approval-list-heading"><div><h2>Pending requests</h2><p>{total} awaiting decision{total === 1 ? "" : "s"}</p></div><span className="pending-count">{total}</span></div>
            {loading && items.length === 0 ? (
              <div className="approval-empty">Loading pending requests…</div>
            ) : !error && items.length === 0 ? (
              <div className="approval-empty"><span className="empty-state-icon" aria-hidden="true">✓</span><strong>No pending approvals</strong><span>Requests that need human review will appear here.</span></div>
            ) : (
              items.map((item) => {
                const actionable = Boolean(
                  item.incident && item.action && item.approval.status === "pending" &&
                  item.action.status === "pending_approval" && item.action.decision === "PENDING_APPROVAL",
                );
                return (
                  <article className="approval-card" key={item.approval.id}>
                    <div className="approval-card-top">
                      <div><span className="eyebrow">PENDING APPROVAL</span><h3>{item.action?.action_type ?? "Recovery action details unavailable"}</h3></div>
                      <span className={`badge ${item.action?.risk_level === "MEDIUM" ? "badge--severity-medium" : "badge--status-investigating"}`}>{item.action?.risk_level ?? "Unknown risk"} risk</span>
                    </div>
                    <div className="approval-context">
                      <span>Incident</span>
                      {item.incident ? <Link href={`/incidents/${item.incident.id}`}>{item.incident.title}</Link> : <strong>Incident details unavailable</strong>}
                    </div>
                    <div className="approval-facts">
                      <div><span>Requested</span><strong>{formatDate(item.approval.requested_at)}</strong></div>
                      <div><span>Policy decision</span><strong>{item.action?.decision ?? "Unavailable"}</strong></div>
                      <div><span>Action state</span><strong>{item.action?.status ?? "Unavailable"}</strong></div>
                    </div>
                    <div className="approval-reason"><strong>Safety policy reason</strong><p>{item.action?.reason ?? "Could not load the action details. Decision controls are disabled until details are available."}</p></div>
                    <label className="approval-note-label" htmlFor={`approval-note-${item.approval.id}`}>Decision note <span>(optional)</span></label>
                    <textarea id={`approval-note-${item.approval.id}`} rows={2} maxLength={1000} value={notes[item.approval.id] ?? ""} onChange={(event) => setNotes((current) => ({ ...current, [item.approval.id]: event.target.value }))} placeholder="Add context for the audit trail" disabled={!actionable || busyId !== null} />
                    <div className="approval-actions">
                      {!actionable && <span className="approval-locked">Action details unavailable or no longer pending; refresh before deciding.</span>}
                      <button className="button button--secondary" onClick={() => void decide(item, "reject")} disabled={!actionable || !actor.trim() || busyId !== null}>{busyId === item.approval.id ? "Saving…" : "Reject"}</button>
                      <button className="button button--primary" onClick={() => void decide(item, "approve")} disabled={!actionable || !actor.trim() || busyId !== null}>{busyId === item.approval.id ? "Saving…" : "Approve simulated action"}</button>
                    </div>
                  </article>
                );
              })
            )}
          </section>
          <footer className="page-footer">Approvals are handled by the existing safety service. An approval executes only the project&apos;s simulated action.</footer>
        </main>
      </div>
    </div>
  );
}