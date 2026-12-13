"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  executeOrchestration,
  getApprovalById,
  getIncidentDetail,
  getOrchestrationHistory,
  getOrchestrationStatus,
  type Approval,
  type AuditEntry,
  type IncidentDetail as IncidentRecord,
  type IncidentDiagnosis,
  type OrchestrationHistory,
  type OrchestrationResponse,
} from "@/lib/api";

type Props = { incidentId: string };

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

function EvidenceList({ items }: { items?: string[] }) {
  if (!items?.length) return <p className="detail-muted">No evidence was stored.</p>;
  return (
    <ul className="evidence-list">
      {items.map((item, index) => <li key={`${index}-${item}`}>{item}</li>)}
    </ul>
  );
}

function DiagnosisCard({ diagnosis }: { diagnosis: IncidentDiagnosis | null }) {
  if (!diagnosis) {
    return (
      <section className="detail-card">
        <div className="detail-card-heading"><span className="detail-card-icon detail-card-icon--blue">D</span><div><h2>Diagnosis</h2><p>Cause and supporting evidence</p></div></div>
        <div className="detail-empty">No diagnosis is stored for this incident.</div>
      </section>
    );
  }
  const confidence =
    typeof diagnosis.confidence_score === "number"
      ? `${diagnosis.confidence_score}%`
      : typeof diagnosis.confidence === "number"
        ? `${Math.round(diagnosis.confidence * 100)}%`
        : null;

  return (
    <section className="detail-card">
      <div className="detail-card-heading"><span className="detail-card-icon detail-card-icon--blue">D</span><div><h2>Diagnosis</h2><p>Cause and supporting evidence</p></div></div>
      <div className="diagnosis-category">{diagnosis.failure_category ?? diagnosis.category ?? "Recorded diagnosis"}</div>
      <dl className="detail-facts">
        <div><dt>Probable cause</dt><dd>{diagnosis.root_cause ?? diagnosis.summary ?? "Not provided"}</dd></div>
        <div><dt>Recommended action</dt><dd>{diagnosis.recommended_action ?? "Not provided"}</dd></div>
        {diagnosis.provider && <div><dt>Diagnosis source</dt><dd>{diagnosis.provider.replaceAll("_", " ")}</dd></div>}
        {confidence && <div><dt>Confidence</dt><dd>{confidence}</dd></div>}
      </dl>
      {diagnosis.explanation && <p className="diagnosis-explanation">{diagnosis.explanation}</p>}
      <div className="evidence-block"><h3>Evidence</h3><EvidenceList items={diagnosis.evidence} /></div>
      {diagnosis.requires_human_review && <div className="escalation-note">This diagnosis requires human review.</div>}
    </section>
  );
}

function LifecycleCard({
  orchestration,
  history,
}: {
  orchestration: OrchestrationResponse | null;
  history: OrchestrationHistory | null;
}) {
  if (!orchestration) {
    return (
      <section className="detail-card">
        <div className="detail-card-heading"><span className="detail-card-icon detail-card-icon--teal">↻</span><div><h2>Orchestration lifecycle</h2><p>Detect → diagnose → recover → verify</p></div></div>
        <div className="detail-empty">Orchestration has not been run for this incident yet.</div>
      </section>
    );
  }

  const recovery = orchestration.recovery_execution_result;
  const verification = orchestration.verification_result;

  return (
    <section className="detail-card lifecycle-card">
      <div className="detail-card-heading"><span className="detail-card-icon detail-card-icon--teal">↻</span><div><h2>Orchestration lifecycle</h2><p>Execution {orchestration.execution_id.slice(0, 8)}</p></div><span className={`badge badge--status-${orchestration.status === "RESOLVED" ? "resolved" : orchestration.status === "FAILED" || orchestration.status === "ESCALATED" ? "open" : "investigating"}`}>{orchestration.status.toLowerCase()}</span></div>

      <div className="lifecycle-summary">
        <div><span>Recovery action</span><strong>{orchestration.selected_recovery_action ?? "Not selected"}</strong><small>{recovery?.status ?? "No recovery result"}</small></div>
        <div><span>Verification</span><strong>{verification?.status ?? "Not available"}</strong><small>{verification ? (verification.verified ? "State verified" : "State not verified") : "No verification result"}</small></div>
      </div>

      {orchestration.escalation?.required && (
        <div className="escalation-note">
          <strong>Escalated for review</strong>
          <p>{orchestration.escalation.reason ?? "Human review is required."}</p>
          {orchestration.escalation.approval_id && <small>Approval ID: {orchestration.escalation.approval_id}</small>}
        </div>
      )}

      <div className="timeline-block">
        <h3>Stage history</h3>
        {history?.items.length ? (
          <ol className="lifecycle-list">
            {history.items.map((item, index) => (
              <li key={item.id}>
                <span className="timeline-step">{index + 1}</span>
                <div className="timeline-content">
                  <div className="timeline-heading"><strong>{item.stage ?? "Stage"}</strong><time>{formatDate(item.timestamp)}</time></div>
                  <p>{item.previous_status ?? "—"} <span aria-hidden="true">→</span> {item.new_status ?? "—"}</p>
                  {item.reason && <small>{item.reason}</small>}
                </div>
              </li>
            ))}
          </ol>
        ) : (
          <p className="detail-muted">No stage history is available.</p>
        )}
      </div>
    </section>
  );
}

function AuditCard({ entries }: { entries: AuditEntry[] }) {
  return (
    <section className="detail-card audit-card">
      <div className="detail-card-heading"><span className="detail-card-icon detail-card-icon--slate">≋</span><div><h2>Audit trail</h2><p>Persisted incident events</p></div><span className="audit-count">{entries.length}</span></div>
      {entries.length ? (
        <ol className="audit-list">
          {entries.map((entry) => (
            <li key={entry.id}>
              <span className="audit-marker" />
              <div><strong>{entry.event_type.replaceAll(".", " · ")}</strong><time>{formatDate(entry.created_at)}</time>{entry.details && <p>{entry.details}</p>}</div>
            </li>
          ))}
        </ol>
      ) : (
        <div className="detail-empty">No audit events are stored for this incident.</div>
      )}
    </section>
  );
}

export default function IncidentDetail({ incidentId }: Props) {
  const [incident, setIncident] = useState<IncidentRecord | null>(null);
  const [orchestration, setOrchestration] = useState<OrchestrationResponse | null>(null);
  const [history, setHistory] = useState<OrchestrationHistory | null>(null);
  const [approval, setApproval] = useState<Approval | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [resuming, setResuming] = useState(false);
  const [resumeError, setResumeError] = useState<string | null>(null);
  const [resumeNotice, setResumeNotice] = useState<string | null>(null);

  const loadIncidentData = useCallback(async () => {
    const [incidentResult, orchestrationResult, historyResult] = await Promise.all([
      getIncidentDetail(incidentId),
      getOrchestrationStatus(incidentId),
      getOrchestrationHistory(incidentId),
    ]);
    const approvalId = orchestrationResult?.escalation?.approval_id;
    const approvalResult = approvalId
      ? await getApprovalById(approvalId).catch(() => null)
      : null;
    return { incidentResult, orchestrationResult, historyResult, approvalResult };
  }, [incidentId]);

  const refresh = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await loadIncidentData();
      setIncident(result.incidentResult);
      setOrchestration(result.orchestrationResult);
      setHistory(result.historyResult);
      setApproval(result.approvalResult);
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "Incident details could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [loadIncidentData]);

  useEffect(() => {
    let active = true;
    loadIncidentData()
      .then((result) => {
        if (!active) return;
        setIncident(result.incidentResult);
        setOrchestration(result.orchestrationResult);
        setHistory(result.historyResult);
        setApproval(result.approvalResult);
      })
      .catch((loadError) => {
        if (!active) return;
        setError(loadError instanceof Error ? loadError.message : "Incident details could not be loaded.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [loadIncidentData]);

  const resumeAfterApproval = async () => {
    if (!incident || approval?.status !== "approved") return;
    if (!window.confirm("Resume this incident's verification step? The backend will check that the approved simulated action succeeded.")) return;
    setResuming(true);
    setResumeError(null);
    setResumeNotice(null);
    try {
      const result = await executeOrchestration(incident.id);
      setResumeNotice(
        result.verification_result?.verified
          ? "Verification succeeded after the approved recovery action."
          : `The lifecycle returned ${result.status}. Review the updated status and history below.`,
      );
      await refresh();
    } catch (resumeFailure) {
      setResumeError(
        resumeFailure instanceof Error
          ? resumeFailure.message
          : "The incident could not resume verification.",
      );
    } finally {
      setResuming(false);
    }
  };

  if (loading && !incident) {
    return <main className="detail-page"><div className="detail-state">Loading incident details…</div></main>;
  }

  if (error || !incident) {
    return (
      <main className="detail-page">
        <Link className="back-link" href="/">← Back to overview</Link>
        <div className="detail-state detail-state--error" role="alert">
          <strong>Incident could not be opened</strong>
          <p>{error ?? "The incident was not found."}</p>
          <button className="button button--secondary" onClick={() => void refresh()} disabled={loading}>Try again</button>
        </div>
      </main>
    );
  }

  const diagnosis = orchestration?.diagnosis_result ?? incident.diagnosis ?? null;

  return (
    <div className="dashboard-shell">
      <aside className="sidebar">
        <Link className="brand" href="/" aria-label="RE:ACT overview"><span className="brand-mark">R</span><span><strong>RE:ACT</strong><small>OPERATIONS</small></span></Link>
        <div className="sidebar-label">WORKSPACE</div>
        <nav className="sidebar-nav" aria-label="Dashboard sections">
          <Link className="nav-item" href="/#overview"><span aria-hidden="true">◈</span> Overview</Link>
          <Link className="nav-item nav-item--active" href="/#incidents" aria-current="page"><span aria-hidden="true">▤</span> Incidents</Link>
          <Link className="nav-item" href="/approvals"><span aria-hidden="true">✓</span> Approvals</Link>
          <Link className="nav-item" href="/audit"><span aria-hidden="true">≋</span> Safety audit</Link>
        </nav>
        <div className="sidebar-bottom"><span className="connection-dot connection-dot--connected" /><span><strong>Local simulation</strong><small>RE:ACT workspace</small></span></div>
      </aside>

      <div className="dashboard-main">
        <header className="topbar"><div className="breadcrumb"><Link href="/">RE:ACT</Link> <span>/</span> Incidents <span>/</span> {incident.id.slice(0, 8)}</div><div className="environment-tag"><span /> LOCAL ENVIRONMENT</div></header>
        <main className="detail-page">
          <Link className="back-link" href="/#incidents">← Back to incidents</Link>
          <section className="detail-heading">
            <div>
              <div className="eyebrow">INCIDENT DETAIL</div>
              <h1>{incident.title}</h1>
              <p>{incident.description || "No description was recorded."}</p>
            </div>
            <div className="detail-badges">
              <span className={`badge badge--severity-${incident.severity}`}>{incident.severity}</span>
              <span className={`badge badge--status-${incident.status}`}><span className="badge-dot" />{incident.status}</span>
            </div>
          </section>

          <section className="detail-meta-grid" aria-label="Incident information">
            <div><span>Incident ID</span><strong title={incident.id}>{incident.id.slice(0, 13)}…</strong></div>
            <div><span>Scenario</span><strong>{incident.scenario.replaceAll("_", " ")}</strong></div>
            <div><span>Created</span><strong>{formatDate(incident.created_at)}</strong></div>
            <div><span>Final status</span><strong>{orchestration?.final_incident_status ?? incident.status}</strong></div>
          </section>

          {orchestration?.status === "ESCALATED" && orchestration.escalation?.approval_id && (
            <section className="resume-panel" aria-live="polite">
              <div>
                <div className="eyebrow">HUMAN APPROVAL</div>
                <h2>
                  {approval?.status === "approved"
                    ? "Recovery approved"
                    : approval?.status === "rejected"
                      ? "Recovery rejected"
                      : approval?.status === "pending"
                        ? "Approval is still pending"
                        : "Approval status unavailable"}
                </h2>
                <p>
                  {approval?.status === "approved"
                    ? "Continue the existing incident so the backend can verify the workflow state."
                    : approval?.status === "pending"
                      ? "Record the human decision in the approval queue before resuming."
                      : approval?.status === "rejected"
                        ? "This recovery was rejected and cannot proceed to verification."
                        : "Open the approval queue and refresh the approval record before continuing."}
                </p>
              </div>
              <div className="resume-controls">
                {(approval?.status === "pending" || approval === null) && <Link className="button button--secondary" href="/approvals">Open approvals</Link>}
                {approval?.status === "approved" && <button className="button button--primary" onClick={() => void resumeAfterApproval()} disabled={resuming}>{resuming ? "Resuming…" : "Resume verification"}</button>}
              </div>
              {resumeError && <p className="resume-message resume-message--error" role="alert">{resumeError}</p>}
              {resumeNotice && <p className="resume-message" role="status">{resumeNotice}</p>}
            </section>
          )}

          <div className="detail-grid">
            <DiagnosisCard diagnosis={diagnosis} />
            <LifecycleCard orchestration={orchestration} history={history} />
            <AuditCard entries={incident.audit_entries ?? []} />
          </div>
          <div className="detail-actions"><button className="button button--secondary" onClick={() => void refresh()} disabled={loading}>{loading ? "Refreshing…" : "Refresh details"}</button></div>
          <footer className="page-footer">Incident and recovery records are read from the local simulated RE:ACT API.</footer>
        </main>
      </div>
    </div>
  );
}