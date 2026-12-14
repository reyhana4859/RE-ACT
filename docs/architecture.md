# RE:ACT Architecture

## Scope

RE:ACT is a local simulation of an AI-assisted incident lifecycle. The frontend and backend run as separate development processes. SQLite persists simulated workflow and incident state. Gemini is optional and is used only for structured diagnosis; the backend never gives the model execution tools.

## Component view

```mermaid
flowchart TB
    Operator[Hackathon operator] --> UI[Next.js dashboard]
    UI -->|/api/backend rewrite| API[FastAPI application]
    API --> Routes[API route modules]
    Routes --> Simulator[Workflow simulator]
    Routes --> Orchestrator[Incident orchestrator]
    Orchestrator --> Investigator[Incident investigator]
    Investigator --> Gemini[Optional Gemini structured diagnosis]
    Investigator --> Rules[Deterministic rule fallback]
    Orchestrator --> Manager[Recovery manager]
    Manager --> Policy[Safety policy engine]
    Policy -->|Allowed low risk| Recovery[Simulated recovery services]
    Policy -->|Medium risk| Approval[Approval service and API]
    Policy -->|Blocked or inconclusive| Escalate[Escalation / open incident]
    Approval --> Recovery
    Recovery --> WorkflowAttempt[Persisted post-recovery workflow attempt]
    WorkflowAttempt --> Verifier[Workflow verifier]
    Verifier -->|Verified| Resolved[Incident resolved]
    Verifier -->|Failed / inconclusive| NotResolved[Open or investigating]
    Routes --> DB[(SQLite)]
    Simulator --> DB
    Orchestrator --> DB
    Manager --> DB
    Verifier --> DB
```

The safety policy and database remain in the backend. The dashboard displays saved state and calls the same API endpoints used by the demo scripts.

## Main modules

| Area | Location | Responsibility |
| --- | --- | --- |
| API application | backend/app/main.py | Builds FastAPI, initializes SQLite, registers handlers and route groups |
| Settings | backend/app/core/config.py | Reads bounded environment settings and optional Gemini key |
| Database | backend/app/db/ | Creates SQLAlchemy tables and additive SQLite compatibility columns |
| API | backend/app/api/routes/ | Health, workflows, incidents, diagnosis, recovery, approvals, audit, orchestration |
| Diagnosis | backend/app/services/incident_investigator.py | Bounds and sanitizes evidence, calls the configured provider, validates the result, records diagnosis |
| Gemini | backend/app/services/gemini_diagnosis.py | Makes a timeout-bounded structured text request; no tool calls are supplied |
| Rule fallback | backend/app/services/rule_based_diagnosis.py | Classifies supported simulated signatures offline |
| Safety | backend/app/services/safety_policy.py | Enforces allowlist, scenario compatibility, risk decisions, retry/action caps, and cooldown |
| Recovery | backend/app/services/recovery_manager.py and recovery_service.py | Selects a candidate, applies policy, records approval or runs a local simulation |
| Orchestration | backend/app/services/orchestrator.py | Persists one lifecycle per incident, handles approval resume, and chooses final status |
| Verification | backend/app/services/workflow_verifier.py | Checks persisted workflow executions and recovery audit before resolution |
| Dashboard | frontend/src/ | Reads incidents and lifecycle state, submits simulated scenarios, and presents approvals and audit |
| Storage | backend/react.db by default | Local SQLite tables for incidents, workflow attempts, recovery actions, approvals, audits, and stages |

## Data path

1. POST /workflows/simulate validates a scenario and creates a failed workflow execution, an incident, a rule-generated initial summary, and audit rows.
2. POST /workflows/orchestrate can run that scenario through diagnosis, recovery, and verification in one request.
3. For a previously created incident, POST /orchestrator/incidents/{id}/execute runs the stage-persisted orchestration. Detection checks for both a workflow.failed audit event and a persisted failed workflow execution.
4. The investigator supplies a bounded context to Gemini if configured. Missing key, provider error, invalid result, or timeout selects the deterministic fallback.
5. RecoveryManager submits the selected action to RecoveryActionService, which must pass SafetyPolicyEngine before execution or approval.
6. A successful recovery result is not enough to resolve an incident. WorkflowSimulator persists a separate recovery attempt; WorkflowVerifier reads persisted state and audit records.
7. Every orchestration transition is written to the shared audit table. The final incident state is persisted with the execution record.

## Persistence

The database defaults to SQLite using DATABASE_URL=sqlite:///./react.db. Start the backend with backend/ as its current directory so the relative URL resolves to backend/react.db. SQLAlchemy models include incidents, workflows, audit entries, approvals, recovery actions, workflow executions, and orchestration executions. Startup creates missing tables and adds selected backward-compatible SQLite columns.

Tests replace the default engine with isolated SQLite engines and do not depend on a developer's local database file.

## External boundaries

The workflow simulator and recovery tools are local code. They do not contact a workflow platform, inventory service, cloud account, or other production system. If GEMINI_API_KEY is configured, sanitized incident context is sent to Google for diagnosis. Keep that key empty for a fully offline diagnosis path. The backend has no user authentication, so keep the demo bound to localhost.
