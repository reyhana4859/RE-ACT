# Incident Workflow

## Lifecycle

```mermaid
flowchart LR
    A[Failure detection] --> B[Incident creation]
    B --> C[AI or rule diagnosis]
    C --> D[Recovery planning]
    D --> E{Safety validation}
    E -->|Unknown, destructive, incompatible, quota/cooldown| X[Block and audit]
    E -->|Low risk allowed| G[Simulated recovery]
    E -->|Medium risk| F[Human approval]
    F -->|Rejected| X
    F -->|Approved| G
    G --> H[Persist separate workflow attempt]
    H --> I{Post-recovery verification}
    I -->|Verified| J[Resolve incident]
    I -->|Failed| K[Leave incident open]
    I -->|Inconclusive| L[Escalate / investigating]
    A -. stages and decisions .-> M[(Audit trail)]
    B -. stages and decisions .-> M
    C -. stages and decisions .-> M
    E -. stages and decisions .-> M
    F -. stages and decisions .-> M
    G -. stages and decisions .-> M
    I -. stages and decisions .-> M
```

Audit records are written during the lifecycle; they are not a final action that can be skipped before the incident is marked resolved.

## Stages

### 1. Failure detection

The simulator accepts one of the three public scenarios: inventory_timeout, invalid_input, or repeated_failure. It persists a failed workflow execution and workflow audit event. The existing-incident orchestrator only starts when it can find both that failed event and a persisted failed workflow run. It rejects malformed incident identifiers with HTTP 422 and returns HTTP 404 for an unknown incident.

### 2. Incident creation

The simulator persists an incident with its scenario, initial rule-based summary, and audit entries. This initial summary is distinct from the structured Phase 4 diagnosis. GET /incidents/{id} returns the incident and its audit events.

### 3. AI diagnosis

IncidentInvestigator collects recent audit records and recovery attempts, masks common secrets and email addresses, and bounds the context to 15,000 characters. If Gemini is configured, it requests a structured diagnosis and validates the returned schema. If no key is set or the provider fails, RuleBasedDiagnosisEngine classifies known failure signatures offline. Diagnosis describes a likely cause, not verified truth.

### 4. Recovery planning

The diagnosis contains a candidate action and confidence score. The deterministic orchestrator escalates when the category is UNKNOWN or confidence is below 70. RecoveryManager maps the diagnosis to a supported recovery operation and asks RecoveryActionService to apply the policy. Recovery preview inputs are optional JSON objects; invalid-input correction and workflow-reset services return previews and do not mutate source records or real workflow state.

### 5. Safety validation

SafetyPolicyEngine checks the exact allowlist and scenario compatibility, the retry count, accepted recovery-action count, and cooldown. LOW-risk allowlisted actions can run automatically when all checks pass. MEDIUM-risk actions are stored as pending approval. Unknown, destructive, unsupported, and HIGH-risk actions are blocked.

### 6. Human approval

A medium-risk action cannot execute while its approval is pending. The explicit approval or rejection endpoint accepts a nonblank actor and an optional note, and can decide a request only once. The API stores the decision and audit entry. After approval, the simulated action is recorded as succeeded and the existing-incident orchestrator must be called again to resume at verification. A rejection is audited and does not execute the action or resolve the incident.

The actor field is caller supplied; this MVP does not authenticate a human identity.

### 7. Recovery execution

All results are local simulated outcomes. The allowed recovery functions do not make production calls or change source data. If recovery fails, orchestration records failure/escalation and does not report success.

### 8. Verification

The orchestrator persists a new workflow execution after an approved or auto-allowed recovery. WorkflowVerifier checks persisted workflow status and recovery evidence. The incident is resolved only when the saved state is verified as successful. A failed verification leaves the incident open; inconclusive evidence keeps it under investigation or escalates for review.

### 9. Audit

The shared audit table records workflow, incident, diagnosis, safety, approval, simulated execution, and orchestration-stage events. GET /incidents/{id} returns incident events; GET /safety/audit lists safety policy decisions; GET /orchestrator/incidents/{id}/history returns ordered orchestration stage transitions.

## Available lifecycle entry points

| Endpoint | Use |
| --- | --- |
| POST /workflows/simulate | Create one simulated failure and incident |
| POST /workflows/orchestrate | Run a one-request workflow from new scenario through verification |
| POST /orchestrator/incidents/{id}/execute | Run a persisted incident through detected, diagnosed, recovery, approval, and verification stages |
| GET /orchestrator/incidents/{id}/status | Read current saved lifecycle result |
| GET /orchestrator/incidents/{id}/history | Read saved stage transitions |

For the human-approval path, use the existing-incident orchestrator with preview input. The dashboard's quick runner sends only the selected scenario and is intended for the default timeout demo.
