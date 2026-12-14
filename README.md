# RE:ACT — Self-Healing AI Operations

**Detect simulated workflow failures, explain likely causes, and safely verify recovery.**

RE:ACT is a hackathon MVP for AI-assisted operations. It combines a deterministic incident workflow with optional Gemini diagnosis, explicit recovery policy checks, human approvals for medium-risk actions, and persisted post-recovery verification. All workflow and recovery effects are simulated locally.

> **Scope:** This project is for demos and development. It is not production-ready and does not connect to real production services.

## Problem

Operational teams often have to connect noisy failure signals to a useful diagnosis, a safe action, and evidence that the action worked. A recommendation alone is not proof of recovery, and an automated action without policy checks or review can create more risk.

## Proposed solution

RE:ACT models that incident lifecycle in a local sandbox. A simulated workflow failure creates an incident and audit entries. A diagnosis engine proposes a likely cause and an allowlisted recovery action. The safety policy either permits a low-risk simulation, requires a person to approve a medium-risk simulation, or blocks the proposal. A separate workflow attempt is persisted and checked before an incident can be marked resolved.

## Objectives

- Demonstrate an end-to-end incident lifecycle with repeatable simulated scenarios.
- Keep AI limited to structured diagnosis; application code makes safety and execution decisions.
- Require explicit approval for medium-risk recovery actions.
- Verify recovery against persisted workflow state.
- Keep an audit trail for incident, diagnosis, policy, approval, execution, and orchestration events.
- Run the demo without Gemini or any production service.

## Key features

- FastAPI endpoints for health, workflow simulation, incidents, diagnosis, recovery, approvals, safety audit, and orchestration.
- SQLite persistence for incidents, workflow runs, recovery actions, approvals, audit entries, and orchestration stages.
- Optional Gemini structured diagnosis with a deterministic offline fallback.
- Explicit recovery allowlist, per-incident retry and action limits, and a cooldown.
- Human approval queue for medium-risk actions; unknown, destructive, and high-risk actions are blocked.
- Next.js dashboard for incident monitoring, incident details, approval decisions, and safety audit history.
- Backend and frontend tests, including the Phase 9 lifecycle validation suite.

## System architecture

```mermaid
flowchart LR
    UI[Next.js dashboard] -->|same-origin API proxy| API[FastAPI]
    API --> SIM[Workflow simulator]
    API --> ORCH[Incident orchestrator]
    ORCH --> INV[Incident investigator]
    INV -->|optional sanitized context| GEM[Gemini]
    INV -->|missing, invalid, or unavailable Gemini| RULE[Rule-based diagnosis]
    ORCH --> REC[Recovery manager]
    REC --> POLICY[Safety policy and allowlist]
    POLICY -->|LOW and allowed| TOOLS[Local simulated recovery tools]
    POLICY -->|MEDIUM| APPROVAL[Human approval API]
    POLICY -->|blocked| AUDIT[Audit trail]
    APPROVAL --> TOOLS
    TOOLS --> VERIFY[Persisted workflow verification]
    VERIFY --> DB[(SQLite)]
    SIM --> DB
    ORCH --> DB
    API --> DB
    VERIFY -->|verified only| RESOLVED[Incident resolved]
```

The UI talks to FastAPI through a Next.js rewrite at /api/backend. The backend is the authority for diagnosis, policy decisions, approvals, simulated recovery, and incident status. Gemini is optional and is never given action-execution tools.

## Technology stack

| Area | Technology |
| --- | --- |
| API | Python, FastAPI, Pydantic |
| Persistence | SQLAlchemy and SQLite |
| Optional diagnosis provider | Google GenAI SDK (Gemini) |
| Offline diagnosis | Deterministic Python rule engine |
| Dashboard | Next.js, React, TypeScript, Tailwind CSS |
| Checks | pytest, Vitest, ESLint, Next.js production build |

## Agent workflow

The application uses a deterministic orchestration service around the diagnosis engine:

1. Detect an eligible failure from persisted workflow and audit records.
2. Create or load the incident and collect bounded, sanitized evidence.
3. Ask Gemini for a structured diagnosis when configured; otherwise use the rule-based fallback.
4. Select the diagnosis recommendation and submit it to the safety policy.
5. Block unsafe or incompatible proposals, queue medium-risk actions for human approval, or allow eligible low-risk simulation.
6. Execute only local simulated recovery behavior.
7. Persist a separate workflow attempt and verify its stored state and recovery audit.
8. Resolve the incident only when verification succeeds; persist stage and audit records throughout.

The one-request workflow endpoint and the existing-incident orchestrator expose related versions of this lifecycle. See [docs/workflow.md](docs/workflow.md).

## Safety and approval mechanism

The only allowlisted actions are:

- LOW: RETRY_WORKFLOW for inventory_timeout and repeated_failure.
- MEDIUM: RESTART_SIMULATED_SERVICE and RESET_SIMULATED_CONNECTION for inventory_timeout; SKIP_INVALID_RECORD for invalid_input.

Medium-risk actions wait for a one-time approval decision. Unknown, destructive, and HIGH-risk actions are blocked. The policy also enforces retry limits, an accepted-action limit, and a cooldown. An action result does not resolve an incident by itself: persisted post-recovery verification is required.

The approval API records an actor name supplied by the caller; this local MVP does not authenticate approver identity. Do not expose the development API to untrusted users. More detail is in [docs/safety.md](docs/safety.md).

## Folder structure

```text
.
├── backend/
│   ├── app/
│   │   ├── api/routes/       # FastAPI route modules
│   │   ├── core/             # Settings and API error handling
│   │   ├── db/               # SQLAlchemy setup and SQLite migrations
│   │   ├── models/           # Persisted entities
│   │   ├── schemas/          # Pydantic request and response models
│   │   └── services/         # Diagnosis, safety, orchestration, recovery, verification
│   ├── tests/                # Backend unit, lifecycle, safety, and API tests
│   └── .env.example          # Placeholder-only local configuration
├── frontend/
│   ├── src/app/              # Next.js pages and styles
│   ├── src/components/       # Incident, approval, and audit dashboards
│   ├── src/lib/api.ts        # Typed backend client
│   └── test/                 # Vitest setup
├── docs/
│   ├── architecture.md
│   ├── workflow.md
│   ├── safety.md
│   ├── api.md
│   ├── demo-guide.md
│   └── screenshots/
├── requirements.txt
└── README.md
```

## Installation

### Prerequisites

- Python 3.11 or newer.
- Node.js 22.x LTS and npm (the production build was verified on Node 22.24.0).
- Git.

Clone the repository, then from its root:

```powershell
py -3.11 -m venv backend/.venv
backend/.venv/Scripts/Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item backend/.env.example backend/.env
```

If the Python launcher is unavailable, use `python -m venv backend/.venv` with an installed Python 3.11+ interpreter.

## Environment configuration

The backend reads environment variables from backend/.env when started with backend/ as the current directory. The checked-in example contains an empty Gemini key and safe local defaults.

| Variable | Default | Purpose |
| --- | --- | --- |
| DATABASE_URL | sqlite:///./react.db | Local SQLite database |
| APP_ENV | development | Application environment label |
| MAX_RECOVERY_RETRIES | 3 | Maximum accepted retry actions per incident |
| MAX_RECOVERY_ACTIONS_PER_INCIDENT | 5 | Maximum accepted recovery proposals per incident |
| RECOVERY_COOLDOWN_SECONDS | 30 | Minimum interval between accepted actions |
| GEMINI_API_KEY | empty | Optional Gemini credential; leave empty for an offline demo |
| GEMINI_MODEL | gemini-3.8-flash | Gemini model name if a key is configured |
| GEMINI_TIMEOUT_SECONDS | 10 | Gemini request timeout, bounded to 120 seconds |

Keep local .env files out of Git. For a no-network, no-paid-call demo, leave GEMINI_API_KEY empty; the rule-based diagnosis is used.

## Backend startup

From the repository root, in a terminal:

```powershell
Set-Location backend
python -m uvicorn app.main:app --reload
```

The API listens on http://127.0.0.1:8000. Check http://127.0.0.1:8000/health and open http://127.0.0.1:8000/docs for interactive OpenAPI documentation. SQLite creates backend/react.db on startup.

## Frontend startup

In a second terminal from the repository root:

```powershell
Set-Location frontend
npm ci
npm run dev
```

Open http://localhost:3000. The frontend calls /api/backend/*, which Next.js rewrites to http://127.0.0.1:8000 by default. To change the backend address, set REACT_API_URL before starting Next.js:

```powershell
$env:REACT_API_URL = 'http://127.0.0.1:8001'
npm run dev
```

## API documentation overview

The primary route groups are:

| Routes | Purpose |
| --- | --- |
| GET /health | API process health |
| POST /workflows/simulate | Create a deterministic simulated failure, incident, and initial audit events |
| POST /workflows/orchestrate | Run the one-request detection, diagnosis, recovery, and verification flow |
| GET /incidents and GET /incidents/{id} | List incidents or read one with audit events |
| POST /incidents/{id}/diagnose and GET /incidents/{id}/diagnosis | Diagnose and retrieve the structured diagnosis |
| POST /incidents/{id}/recover and /recovery-actions | Run or inspect simulated recovery |
| GET /approvals, POST /approvals/{id}/approve, POST /approvals/{id}/reject | Review medium-risk actions |
| GET /safety/audit | Read persisted safety policy decisions |
| POST /orchestrator/incidents/{id}/execute | Run or resume orchestration for an existing incident |
| GET /orchestrator/incidents/{id}/status and /history | Read saved lifecycle status and stages |

See [docs/api.md](docs/api.md) or the running OpenAPI UI at /docs for parameters, request shapes, and status codes.

## Example simulated failure and recovery

With the backend running, use PowerShell from any directory:

```powershell
$result = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/workflows/orchestrate' -ContentType 'application/json' -Body '{"scenario":"inventory_timeout"}'
$result.diagnosis.provider
$result.recovery.status
$result.verification.status
$result.incident.status
```

With GEMINI_API_KEY empty, the expected path uses RULE_BASED_FALLBACK, recommends RETRY_WORKFLOW, records a local simulated retry, verifies a separate persisted attempt, and resolves the incident only if verification succeeds. See [docs/demo-guide.md](docs/demo-guide.md) for the approval-required scenario.

## Testing and quality checks

From the repository root:

```powershell
Set-Location backend
python -m pytest -q
```

In another terminal, from the repository root:

```powershell
Set-Location frontend
npm test
npm run lint
npm run build
```

Backend tests use isolated databases and mocked diagnosis providers. They do not require a Gemini key or make paid Gemini requests. The frontend test suite uses Vitest. A Phase 9 validation report file is not included in this checkout; backend/tests/test_phase9_validation.py is the available Phase 9 validation record.

## Screenshots

No screenshots were included in this checkout. The views to capture for a submission are the operations overview, incident detail with diagnosis and verification, approval queue, and safety audit. Save approved captures under docs/screenshots/ and embed them here when available.

## Team and contributor credits

Project owner: [reyhana4859](https://github.com/reyhana4859). Code contributions are attributed in the repository's Git history. No separate hackathon team roster was included in this checkout; add the team's preferred names and links before submission.

## Current limits

RE:ACT is a simulated hackathon MVP. It has no production connectors, no authenticated users or approver identity, and no external action execution. The local approval endpoint requires an explicit decision but trusts the actor field supplied by its caller. Optional Gemini diagnosis is an external provider call; the demo guide keeps it disabled. Do not claim production readiness.
