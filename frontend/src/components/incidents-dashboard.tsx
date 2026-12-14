"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  createSimulatedIncident,
  executeOrchestration,
  getIncidents,
  type FailureScenario,
  type Incident,
  type IncidentFilter,
  type IncidentListResponse,
} from "@/lib/api";

type ApiState = "checking" | "connected" | "offline";

const filters: { value: IncidentFilter; label: string }[] = [
  { value: "all", label: "All statuses" },
  { value: "open", label: "Open" },
  { value: "investigating", label: "Investigating" },
  { value: "resolved", label: "Resolved" },
  { value: "closed", label: "Closed" },
];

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

function IncidentRow({ incident }: { incident: Incident }) {
  return (
    <tr>
      <td>
        <div className="incident-name">
          <Link className="incident-name-link" href={`/incidents/${incident.id}`}>
            {incident.title}
          </Link>
        </div>
        <div className="incident-description">
          {incident.description || incident.scenario.replaceAll("_", " ")}
        </div>
        <div className="incident-id">ID {incident.id.slice(0, 8)}</div>
      </td>
      <td>
        <span className={`badge badge--severity-${incident.severity}`}>
          {incident.severity}
        </span>
      </td>
      <td>
        <span className={`badge badge--status-${incident.status}`}>
          <span className="badge-dot" aria-hidden="true" />
          {incident.status}
        </span>
      </td>
      <td className="scenario-cell">{incident.scenario.replaceAll("_", " ")}</td>
      <td className="date-cell">{formatDate(incident.created_at)}</td>
    </tr>
  );
}

export default function IncidentsDashboard() {
  const [filter, setFilter] = useState<IncidentFilter>("all");
  const [data, setData] = useState<IncidentListResponse | null>(null);
  const [apiState, setApiState] = useState<ApiState>("checking");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [scenario, setScenario] = useState<FailureScenario>("inventory_timeout");
  const [runningScenario, setRunningScenario] = useState(false);
  const [runOutcome, setRunOutcome] = useState<{
    incidentId: string;
    status: string;
    selectedAction: string | null;
    verified: boolean;
    escalated: boolean;
  } | null>(null);
  const [runFailure, setRunFailure] = useState<{ message: string; incidentId?: string } | null>(null);
  const [activityMonths, setActivityMonths] = useState<{ key: string; label: string }[]>([]);

  useEffect(() => {
    const now = new Date();
    const months = Array.from({ length: 6 }, (_, index) => {
      const date = new Date(now.getFullYear(), now.getMonth() - (5 - index), 1);
      return {
        key: `${date.getFullYear()}-${date.getMonth()}`,
        label: date.toLocaleDateString("en", { month: "short" }),
      };
    });
    setActivityMonths(months);
  }, []);

  const loadIncidents = useCallback(() => getIncidents(filter), [filter]);

  const refresh = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await loadIncidents();
      setData(result);
      setApiState("connected");
    } catch (requestError) {
      setApiState("offline");
      setError(
        requestError instanceof Error
          ? requestError.message
          : "The incident list could not be loaded.",
      );
    } finally {
      setLoading(false);
    }
  }, [loadIncidents]);

  useEffect(() => {
    let active = true;
    loadIncidents()
      .then((result) => {
        if (!active) return;
        setData(result);
        setApiState("connected");
      })
      .catch((requestError) => {
        if (!active) return;
        setApiState("offline");
        setError(
          requestError instanceof Error
            ? requestError.message
            : "The incident list could not be loaded.",
        );
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [loadIncidents]);

  const runScenario = async () => {
    setRunningScenario(true);
    setRunOutcome(null);
    setRunFailure(null);
    let createdIncidentId: string | undefined;
    try {
      const incident = await createSimulatedIncident(scenario);
      createdIncidentId = incident.id;
      const result = await executeOrchestration(createdIncidentId);
      setRunOutcome({
        incidentId: createdIncidentId,
        status: result.status,
        selectedAction: result.selected_recovery_action ?? null,
        verified: result.verification_result?.verified === true,
        escalated: result.status === "ESCALATED" || result.escalation?.required === true,
      });
      await refresh();
    } catch (runError) {
      setRunFailure({
        message: runError instanceof Error ? runError.message : "The simulated workflow could not be completed.",
        incidentId: createdIncidentId,
      });
      if (createdIncidentId) await refresh();
    } finally {
      setRunningScenario(false);
    }
  };

  const incidents = data?.items ?? [];
  const openCount = incidents.filter((item) => item.status === "open").length;
  const resolvedCount = incidents.filter((item) => item.status === "resolved").length;
  const urgentCount = incidents.filter(
    (item) => item.severity === "high" || item.severity === "critical",
  ).length;
  const severityCounts = {
    critical: incidents.filter((item) => item.severity === "critical").length,
    high: incidents.filter((item) => item.severity === "high").length,
    medium: incidents.filter((item) => item.severity === "medium").length,
    low: incidents.filter((item) => item.severity === "low").length,
  };
  const maxSeverityCount = Math.max(1, ...Object.values(severityCounts));
  const activityCounts = activityMonths.map((month) => ({
    ...month,
    count: incidents.filter((item) => {
      const created = new Date(item.created_at);
      return !Number.isNaN(created.getTime()) && `${created.getFullYear()}-${created.getMonth()}` === month.key;
    }).length,
  }));
  const maxActivityCount = Math.max(1, ...activityCounts.map((month) => month.count));

  return (
    <div className="dashboard-shell">
      <aside className="sidebar">
        <a className="brand" href="#overview" aria-label="RE:ACT overview">
          <span className="brand-mark">R</span>
          <span>
            <strong>RE:ACT</strong>
            <small>OPERATIONS</small>
          </span>
        </a>

        <div className="sidebar-label">WORKSPACE</div>
        <nav className="sidebar-nav" aria-label="Dashboard sections">
          <a className="nav-item nav-item--active" href="#overview">
            <span aria-hidden="true">◈</span> Overview
          </a>
          <a className="nav-item" href="#incidents">
            <span aria-hidden="true">▤</span> Incidents
          </a>
          <Link className="nav-item" href="/approvals">
            <span aria-hidden="true">✓</span> Approvals
          </Link>
          <Link className="nav-item" href="/audit">
            <span aria-hidden="true">≋</span> Safety audit
          </Link>
        </nav>

        <div className="sidebar-bottom">
          <span className={`connection-dot connection-dot--${apiState}`} />
          <span>
            <strong>
              {apiState === "connected"
                ? "API connected"
                : apiState === "offline"
                  ? "API unavailable"
                  : "Checking API"}
            </strong>
            <small>Local simulation</small>
          </span>
        </div>
      </aside>

      <div className="dashboard-main">
        <header className="topbar">
          <div className="breadcrumb">RE:ACT <span>/</span> Control room</div>
          <div className="environment-tag"><span /> LOCAL ENVIRONMENT</div>
        </header>

        <main id="overview" className="page-content">
          <section className="page-heading">
            <div>
              <div className="eyebrow">INCIDENT MANAGEMENT</div>
              <h1>Operations overview</h1>
              <p>Monitor incidents and their recovery lifecycle in one place.</p>
            </div>
            <button className="button button--secondary" onClick={() => void refresh()} disabled={loading}>
              <span className={loading ? "refresh-icon refresh-icon--spinning" : "refresh-icon"} aria-hidden="true">↻</span>
              {loading ? "Refreshing" : "Refresh data"}
            </button>
          </section>

          {error && (
            <div className="error-banner" role="alert">
              <div>
                <strong>Could not load incidents</strong>
                <p>{error} Check that the FastAPI server is running at port 8000.</p>
              </div>
              <button className="button button--small" onClick={() => void refresh()} disabled={loading}>
                Retry
              </button>
            </div>
          )}

          <section className="run-panel" aria-labelledby="run-heading">
            <div className="run-panel-copy">
              <div className="eyebrow">SAFE SIMULATION</div>
              <h2 id="run-heading">Run a workflow scenario</h2>
              <p>Create a simulated incident, then run the existing detect → diagnose → recover → verify lifecycle.</p>
            </div>
            <div className="run-controls">
              <label className="run-select-label" htmlFor="workflow-scenario">Failure scenario</label>
              <select
                id="workflow-scenario"
                className="run-select"
                value={scenario}
                onChange={(event) => setScenario(event.target.value as FailureScenario)}
                disabled={runningScenario}
              >
                <option value="inventory_timeout">Inventory timeout</option>
                <option value="invalid_input">Invalid input</option>
                <option value="repeated_failure">Repeated failure</option>
              </select>
              <button className="button button--primary" onClick={() => void runScenario()} disabled={runningScenario}>
                {runningScenario ? "Running lifecycle…" : "Run scenario"}
              </button>
            </div>
          </section>

          {runOutcome && (
            <div className={`run-result ${runOutcome.verified ? "run-result--success" : runOutcome.escalated ? "run-result--review" : "run-result--neutral"}`} role="status">
              <div>
                <strong>
                  {runOutcome.verified
                    ? "Recovery verified"
                    : runOutcome.escalated
                      ? "Human review required"
                      : `Orchestration ${runOutcome.status.toLowerCase()}`}
                </strong>
                <p>
                  {runOutcome.verified
                    ? `The workflow state was verified after ${runOutcome.selectedAction ?? "recovery"}.`
                    : "Open the incident detail to review the recorded outcome."}
                </p>
              </div>
              <Link className="run-result-link" href={`/incidents/${runOutcome.incidentId}`}>View incident →</Link>
            </div>
          )}

          {runFailure && (
            <div className="run-result run-result--error" role="alert">
              <div><strong>Scenario could not finish</strong><p>{runFailure.message}</p>{runFailure.incidentId && <p>The simulated incident was created; orchestration did not finish.</p>}</div>
              {runFailure.incidentId && <Link className="run-result-link" href={`/incidents/${runFailure.incidentId}`}>Review incident →</Link>}
            </div>
          )}

          <section className="stats-grid" aria-label="Incident summary">
            <article className="stat-card stat-card--blue">
              <div className="stat-card-top"><span>Total incidents</span><span className="stat-icon">▤</span></div>
              <strong>{data?.total ?? "—"}</strong>
              <small>Matching the selected filter</small>
            </article>
            <article className="stat-card stat-card--amber">
              <div className="stat-card-top"><span>Open in latest results</span><span className="stat-icon">◷</span></div>
              <strong>{data ? openCount : "—"}</strong>
              <small>Across up to 50 loaded incidents</small>
            </article>
            <article className="stat-card stat-card--green">
              <div className="stat-card-top"><span>Resolved in latest results</span><span className="stat-icon">✓</span></div>
              <strong>{data ? resolvedCount : "—"}</strong>
              <small>Confirmed incident status</small>
            </article>
            <article className="stat-card stat-card--red">
              <div className="stat-card-top"><span>High severity in latest results</span><span className="stat-icon">!</span></div>
              <strong>{data ? urgentCount : "—"}</strong>
              <small>High or critical severity</small>
            </article>
          </section>

          <section className="analytics-grid" aria-label="Incident analytics">
            <article className="panel analytics-panel">
              <div className="panel-heading">
                <div><h2>Incident activity</h2><p>Incidents created in the last six months · latest loaded results</p></div>
                <span className="chart-period">6 MONTHS</span>
              </div>
              <div className="activity-chart" role="img" aria-label={activityCounts.map((month) => `${month.label}: ${month.count} incidents`).join(", ")}>
                {activityCounts.map((month) => (
                  <div className="activity-column" key={month.key}>
                    <span className="activity-value">{month.count || ""}</span>
                    <div className="activity-track"><span className="activity-bar" style={{ height: `${Math.max(5, (month.count / maxActivityCount) * 100)}%` }} /></div>
                    <span className="activity-label">{month.label}</span>
                  </div>
                ))}
              </div>
              <div className="chart-footnote">Based on the incidents currently loaded from the API. Empty months show zero activity.</div>
            </article>
            <article className="panel analytics-panel severity-panel">
              <div className="panel-heading">
                <div><h2>Severity distribution</h2><p>Breakdown of loaded incidents</p></div>
                <span className="chart-period">LIVE DATA</span>
              </div>
              <div className="severity-content">
                <div className="severity-ring" style={{ background: `conic-gradient(#fb7185 0% ${incidents.length ? severityCounts.critical / incidents.length * 100 : 0}%, #f5a65b ${incidents.length ? severityCounts.critical / incidents.length * 100 : 0}% ${incidents.length ? (severityCounts.critical + severityCounts.high) / incidents.length * 100 : 0}%, #8b83ff ${incidents.length ? (severityCounts.critical + severityCounts.high) / incidents.length * 100 : 0}% ${incidents.length ? (severityCounts.critical + severityCounts.high + severityCounts.medium) / incidents.length * 100 : 0}%, #36c9b3 ${incidents.length ? (severityCounts.critical + severityCounts.high + severityCounts.medium) / incidents.length * 100 : 0}% 100%)` }}>
                  <div><strong>{data?.total ?? "—"}</strong><span>INCIDENTS</span></div>
                </div>
                <div className="severity-legend">
                  {(["critical", "high", "medium", "low"] as const).map((level) => (
                    <div className="severity-legend-row" key={level}>
                      <span className={`severity-dot severity-dot--${level}`} />
                      <span>{level}</span><strong>{data ? severityCounts[level] : "—"}</strong>
                      <div className="severity-meter"><span style={{ width: `${(severityCounts[level] / maxSeverityCount) * 100}%` }} /></div>
                    </div>
                  ))}
                </div>
              </div>
              <div className="chart-footnote">Severity counts reflect the current status filter and loaded page.</div>
            </article>
          </section>

          <section id="incidents" className="panel">
            <div className="panel-heading">
              <div>
                <h2>Recent incidents</h2>
                <p>Newest incidents first. Select a status to narrow the list.</p>
              </div>
              <label className="filter-control">
                <span>Status</span>
                <select value={filter} onChange={(event) => setFilter(event.target.value as IncidentFilter)}>
                  {filters.map((option) => (
                    <option key={option.value} value={option.value}>{option.label}</option>
                  ))}
                </select>
              </label>
            </div>

            <div className="table-scroll">
              <table className="incident-table">
                <thead>
                  <tr>
                    <th scope="col">Incident</th>
                    <th scope="col">Severity</th>
                    <th scope="col">Status</th>
                    <th scope="col">Scenario</th>
                    <th scope="col">Created</th>
                  </tr>
                </thead>
                <tbody>
                  {loading && incidents.length === 0 ? (
                    <tr><td className="table-message" colSpan={5}>Loading incidents…</td></tr>
                  ) : error && incidents.length === 0 ? (
                    <tr><td className="table-message" colSpan={5}>Incident data is unavailable until the API reconnects.</td></tr>
                  ) : incidents.length === 0 ? (
                    <tr>
                      <td className="table-message" colSpan={5}>
                        <div className="empty-state">
                          <span className="empty-state-icon" aria-hidden="true">✓</span>
                          <strong>No incidents found</strong>
                          <span>There are no incidents for this status filter yet.</span>
                        </div>
                      </td>
                    </tr>
                  ) : (
                    incidents.map((incident) => <IncidentRow key={incident.id} incident={incident} />)
                  )}
                </tbody>
              </table>
            </div>
            <div className="panel-footer">
              <span>{data ? `Showing ${incidents.length} of ${data.total}` : "Waiting for API data"}</span>
              <span className={`api-indicator api-indicator--${apiState}`}>
                <span className="connection-dot connection-dot--small" />
                {apiState === "connected" ? "Connected" : apiState === "offline" ? "Disconnected" : "Checking"}
              </span>
            </div>
          </section>

          <footer className="page-footer">
            RE:ACT uses simulated workflows. No production services or workflows are contacted.
          </footer>
        </main>
      </div>
    </div>
  );
}