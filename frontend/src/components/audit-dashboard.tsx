"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";
import { getSafetyAudit, type SafetyAuditRecord } from "@/lib/api";

const pageSize = 50;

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

function DecisionBadge({ decision }: { decision: string }) {
  const kind = decision === "ALLOWED" ? "allowed" : decision === "BLOCKED" ? "blocked" : "pending";
  return <span className={`decision-badge decision-badge--${kind}`}>{decision.replaceAll("_", " ")}</span>;
}

function AuditRow({ item }: { item: SafetyAuditRecord }) {
  return (
    <tr>
      <td className="date-cell">{formatDate(item.timestamp)}</td>
      <td><strong className="audit-action-name">{item.proposed_action}</strong><p className="audit-reason">{item.reason}</p></td>
      <td><span className={`badge ${item.risk_level === "LOW" ? "badge--severity-low" : item.risk_level === "MEDIUM" ? "badge--severity-medium" : "badge--severity-critical"}`}>{item.risk_level}</span></td>
      <td><DecisionBadge decision={item.decision} /></td>
      <td>{item.actor}</td>
      <td><Link className="audit-incident-link" href={`/incidents/${item.incident_id}`}>{item.incident_id.slice(0, 8)} →</Link></td>
    </tr>
  );
}

export default function AuditDashboard() {
  const [filterInput, setFilterInput] = useState("");
  const [incidentFilter, setIncidentFilter] = useState("");
  const [offset, setOffset] = useState(0);
  const [items, setItems] = useState<SafetyAuditRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadAudit = useCallback(
    () => getSafetyAudit(incidentFilter, offset),
    [incidentFilter, offset],
  );

  const refresh = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await loadAudit();
      setItems(result.items);
      setTotal(result.total);
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "The safety audit could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [loadAudit]);

  useEffect(() => {
    let active = true;
    loadAudit()
      .then((result) => {
        if (!active) return;
        setItems(result.items);
        setTotal(result.total);
      })
      .catch((loadError) => {
        if (!active) return;
        setError(loadError instanceof Error ? loadError.message : "The safety audit could not be loaded.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [loadAudit]);

  const applyFilter = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setOffset(0);
    setIncidentFilter(filterInput.trim());
  };
  const firstNumber = total === 0 ? 0 : offset + 1;
  const lastNumber = Math.min(offset + items.length, total);

  return (
    <div className="dashboard-shell">
      <aside className="sidebar">
        <Link className="brand" href="/" aria-label="RE:ACT overview"><span className="brand-mark">R</span><span><strong>RE:ACT</strong><small>OPERATIONS</small></span></Link>
        <div className="sidebar-label">WORKSPACE</div>
        <nav className="sidebar-nav" aria-label="Dashboard sections">
          <Link className="nav-item" href="/#overview"><span aria-hidden="true">◈</span> Overview</Link>
          <Link className="nav-item" href="/#incidents"><span aria-hidden="true">▤</span> Incidents</Link>
          <Link className="nav-item" href="/approvals"><span aria-hidden="true">✓</span> Approvals</Link>
          <Link className="nav-item nav-item--active" href="/audit" aria-current="page"><span aria-hidden="true">≋</span> Safety audit</Link>
        </nav>
        <div className="sidebar-bottom"><span className="connection-dot connection-dot--connected" /><span><strong>Local simulation</strong><small>Read-only audit view</small></span></div>
      </aside>

      <div className="dashboard-main">
        <header className="topbar"><div className="breadcrumb"><Link href="/">RE:ACT</Link> <span>/</span> Safety audit</div><div className="environment-tag"><span /> LOCAL ENVIRONMENT</div></header>
        <main className="page-content">
          <section className="page-heading">
            <div><div className="eyebrow">POLICY HISTORY</div><h1>Safety audit</h1><p>Read the saved decisions made by the recovery safety policy.</p></div>
            <button className="button button--secondary" onClick={() => void refresh()} disabled={loading}>{loading ? "Refreshing…" : "Refresh audit"}</button>
          </section>

          <section className="audit-filter-panel">
            <div><strong>Audit records</strong><p>Showing saved policy decisions. This view does not create or change records.</p></div>
            <form className="audit-filter-form" onSubmit={applyFilter}>
              <label htmlFor="audit-incident-id">Filter by incident ID</label>
              <input id="audit-incident-id" value={filterInput} onChange={(event) => setFilterInput(event.target.value)} placeholder="Optional incident ID" />
              <button className="button button--secondary" type="submit">Apply filter</button>
              {incidentFilter && <button className="text-button" type="button" onClick={() => { setFilterInput(""); setOffset(0); setIncidentFilter(""); }}>Clear</button>}
            </form>
          </section>

          {error && <div className="error-banner" role="alert"><div><strong>Could not load audit records</strong><p>{error}</p></div><button className="button button--small" onClick={() => void refresh()} disabled={loading}>Retry</button></div>}

          <section className="panel">
            <div className="panel-heading"><div><h2>Policy decisions</h2><p>{total} saved record{total === 1 ? "" : "s"}{incidentFilter ? " for this incident" : ""}</p></div></div>
            <div className="table-scroll">
              <table className="incident-table safety-audit-table">
                <thead><tr><th scope="col">Recorded</th><th scope="col">Proposed action and reason</th><th scope="col">Risk</th><th scope="col">Decision</th><th scope="col">Actor</th><th scope="col">Incident</th></tr></thead>
                <tbody>
                  {loading && items.length === 0 ? <tr><td className="table-message" colSpan={6}>Loading audit records…</td></tr>
                    : error && items.length === 0 ? <tr><td className="table-message" colSpan={6}>Audit records are unavailable until the API reconnects.</td></tr>
                      : items.length === 0 ? <tr><td className="table-message" colSpan={6}><div className="empty-state"><span className="empty-state-icon" aria-hidden="true">≋</span><strong>No policy decisions found</strong><span>Saved recovery safety decisions will appear here.</span></div></td></tr>
                        : items.map((item) => <AuditRow key={item.id} item={item} />)}
                </tbody>
              </table>
            </div>
            <div className="audit-pagination">
              <span>{loading ? "Refreshing records…" : `Showing ${firstNumber}–${lastNumber} of ${total}`}</span>
              <div><button className="button button--small" onClick={() => setOffset((current) => Math.max(0, current - pageSize))} disabled={loading || offset === 0}>Previous</button><button className="button button--small" onClick={() => setOffset((current) => current + pageSize)} disabled={loading || offset + pageSize >= total}>Next</button></div>
            </div>
          </section>
          <footer className="page-footer">Safety audit records come from the existing persisted policy audit endpoint.</footer>
        </main>
      </div>
    </div>
  );
}