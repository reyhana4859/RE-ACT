# RE:ACT — Self-Healing AI Operations

Initial backend foundation for the RE:ACT hackathon project. Failures and recovery actions are simulated; the project does not connect to production systems.

## Foundation

- FastAPI application with `GET /health` and interactive API docs.
- SQLite database setup with Incident, Workflow, AuditEntry, and RecoveryAction entities.
- Pydantic models for API representations.
- Modular application, database, model, schema, and error-handling packages.

## Phase 2: workflow simulation

The simulator creates local, deterministic examples only. It does not connect to production systems, use an LLM, or perform recovery actions.

- `backend/app/main.py` builds the FastAPI application and registers route modules.
- `backend/app/api/routes/workflows.py` exposes the simulated workflow endpoint.
- `backend/app/api/routes/incidents.py` lists incidents and retrieves one incident with its audit trail.
- `backend/app/services/workflow_simulator.py` generates the three simulated failures and stores incidents/audit events.
- `backend/app/schemas/` defines validated Pydantic models for incidents, workflows, audit entries, recovery actions, and diagnoses.
- `backend/app/db/setup.py` creates tables and adds Phase 2 columns to an existing Phase 1 SQLite database.
- `backend/tests/test_workflow_simulation.py` tests all scenarios, validation, incident reads, health, and migration.

### Run and test (PowerShell)

From the repository root:

```powershell
py -3.11 -m venv backend/.venv
backend/.venv/Scripts/Activate.ps1
python -m pip install -r requirements.txt
Set-Location backend
python -m uvicorn app.main:app --reload
```

In another terminal, from `backend/`, run `python -m pytest -q`. Tests use an isolated in-memory SQLite database.

### API examples

Simulate an inventory timeout:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/workflows/simulate -ContentType 'application/json' -Body '{"scenario":"inventory_timeout"}'
```

Set `scenario` to `invalid_input` or `repeated_failure` to run the other simulated failures. The response includes the workflow status and attempt count, the new open incident with diagnosis, and audit events. List incidents with `GET /incidents`; retrieve one and its audit history with `GET /incidents/{incident_id}`. Invalid requests return HTTP 422 and unknown IDs return HTTP 404.

Example response shape:

```json
{
  "workflow": {"id": "<workflow-id>", "name": "inventory-sync", "status": "failed", "attempt_count": 1, "simulated": true},
  "incident": {"id": "<incident-id>", "title": "Inventory service timeout", "severity": "high", "status": "open", "scenario": "inventory_timeout"},
  "diagnosis": {"category": "service_timeout", "summary": "The simulated inventory workflow timed out.", "root_cause": "Inventory service did not respond.", "evidence": ["timeout"], "recommended_action": "Check the simulated dependency before retrying.", "confidence": 0.98, "simulated": true},
  "audit_entries": [{"event_type": "workflow.started"}, {"event_type": "workflow.failed"}, {"event_type": "incident.created"}]
}
```

## Run locally (PowerShell)

From the repository root:

```powershell
py -3.11 -m venv backend/.venv
backend/.venv/Scripts/Activate.ps1
python -m pip install -r requirements.txt
Copy-Item backend/.env.example backend/.env
Set-Location backend
python -m uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000/health` to check the API and `http://127.0.0.1:8000/docs` for interactive documentation. SQLite creates `backend/react.db` on startup.

The React/Next.js dashboard is available in `frontend/`; setup instructions are in the Phase 8 section below.

## Phase 3: safety policy and approvals

Every recovery proposal is passed through `backend/app/services/safety_policy.py` before any simulated action can run. The policy checks the explicit allowlist, incident scenario compatibility, destructive action markers, retry/action limits, and cooldown. `backend/app/services/recovery_service.py` records the decision, creates approval requests when needed, and performs only local simulated results after authorization.

The allowlist is `RETRY_WORKFLOW`, `RESTART_SIMULATED_SERVICE`, `RESET_SIMULATED_CONNECTION`, and `SKIP_INVALID_RECORD`. `RETRY_WORKFLOW` is LOW risk and may run automatically when policy checks pass. The other allowlisted actions are MEDIUM risk and stay pending until a person approves them. Unknown, destructive, and HIGH risk actions are BLOCKED. Allowlisted actions also have incident scenario compatibility rules.

Defaults are at most 3 retries and 5 accepted recovery proposals per incident, with a 30-second cooldown between accepted attempts. Configure `MAX_RECOVERY_RETRIES`, `MAX_RECOVERY_ACTIONS_PER_INCIDENT`, and `RECOVERY_COOLDOWN_SECONDS` in `backend/.env`. A blocked proposal is audited but does not count against the accepted action quota. A pending approval does count, preventing unbounded queued proposals.

### Phase 3 API examples

- `POST /incidents/{incident_id}/recovery-actions/evaluate` evaluates a proposal and either simulates a LOW-risk allowlisted action, blocks it, or creates a human approval request.
- `GET /incidents/{incident_id}/recovery-actions` returns that incident's action history.
- `GET /safety/audit` returns policy decisions, optionally filtered by `incident_id`.
- `GET /approvals` lists approval requests; `status=pending` filters the queue.
- `POST /approvals/{approval_id}/approve` and `POST /approvals/{approval_id}/reject` record a human decision.

Evaluate an action for an existing incident:

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/incidents/$incidentId/recovery-actions/evaluate" -ContentType 'application/json' -Body '{"action_type":"RETRY_WORKFLOW"}'
```

A medium-risk action returns `decision: PENDING_APPROVAL` and an approval ID. It is not executed at that point. List pending approvals, then approve or reject one with an actor name:

The evaluation response is shaped like this (identifiers and timestamps vary):

```json
{
  "recovery_action": {
    "action_type": "RESTART_SIMULATED_SERVICE",
    "risk_level": "MEDIUM",
    "decision": "PENDING_APPROVAL",
    "status": "pending_approval",
    "executed_at": null
  },
  "approval": {
    "id": "<approval-id>",
    "status": "pending",
    "decided_by": null,
    "decided_at": null
  }
}
```

```powershell
Invoke-RestMethod 'http://127.0.0.1:8000/approvals?status=pending'
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/approvals/$approvalId/approve" -ContentType 'application/json' -Body '{"actor":"operator-1","note":"Reviewed simulated impact"}'
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/approvals/$approvalId/reject" -ContentType 'application/json' -Body '{"actor":"operator-1","note":"Do not proceed"}'
```

View an incident's action history and the safety decision audit:

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/incidents/$incidentId/recovery-actions"
Invoke-RestMethod "http://127.0.0.1:8000/safety/audit?incident_id=$incidentId"
```

Approval decisions are single-use. Repeating an approve/reject request returns HTTP 409. Approval and execution events are saved in the same SQLite audit table as Phase 2 events, and approvals and action decisions use additive SQLite migrations.

## Phase 4: AI diagnosis engine

The diagnosis API gathers the incident type/status, bounded workflow audit history, error messages, failed-service hints, and prior recovery attempts. `backend/app/services/incident_investigator.py` builds the investigation context; `log_sanitizer.py` masks common credential fields, bearer tokens, URL passwords, and email addresses before context leaves the application.

`backend/app/services/gemini_diagnosis.py` uses Google's official `google-genai` Python SDK with a configurable model and request timeout. Gemini receives a Pydantic response schema and its JSON is validated again locally. The API key is loaded from `GEMINI_API_KEY`; it is never returned or included in log messages. No tools or action-execution functions are passed to the model.

If the key is absent, Gemini times out, returns invalid data, or raises an API/provider error, `rule_based_diagnosis.py` classifies known signatures and creates the same validated diagnosis structure offline. The response identifies `GEMINI` or `RULE_BASED_FALLBACK`. Diagnoses are hypotheses, not verified causes.

Every recommended action is submitted to the Phase 3 policy engine. This diagnosis endpoint uses policy validation with execution disabled: LOW risk recommendations are recorded as allowed but remain unexecuted; MEDIUM risk recommendations create a pending human approval; unknown, destructive, incompatible, or HIGH risk recommendations are blocked. Existing Phase 3 approval routes retain their behavior.

### Gemini configuration

Copy `backend/.env.example` to `backend/.env`, then set:

```dotenv
GEMINI_API_KEY=your-google-ai-studio-key
GEMINI_MODEL=gemini-3.8-flash
GEMINI_TIMEOUT_SECONDS=10
```

Keep `.env` local and do not commit the key. `GEMINI_MODEL` and timeout can be changed without code edits. The app continues to work when `GEMINI_API_KEY` is empty.

### Diagnosis API examples

Diagnose an incident (created first by `POST /workflows/simulate`):

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/incidents/$incidentId/diagnose"
Invoke-RestMethod "http://127.0.0.1:8000/incidents/$incidentId/diagnosis"
```

Example `POST /incidents/{incident_id}/diagnose` response (IDs and timestamps vary):

```json
{
  "diagnosis": {
    "incident_id": "<incident-id>",
    "failure_category": "TIMEOUT",
    "root_cause": "A workflow dependency likely did not respond within its simulated timeout.",
    "evidence": ["Simulated inventory service exceeded its configured timeout."],
    "confidence_score": 88,
    "recommended_action": "RETRY_WORKFLOW",
    "explanation": "The evidence suggests a likely timeout; this is not verified truth.",
    "requires_human_review": false,
    "provider": "RULE_BASED_FALLBACK",
    "diagnosed_at": "<timestamp>"
  },
  "recommendation_safety": {
    "recovery_action": {
      "action_type": "RETRY_WORKFLOW",
      "risk_level": "LOW",
      "decision": "ALLOWED",
      "status": "pending",
      "executed_at": null
    },
    "approval": null
  }
}
```

The diagnosis and `incident.diagnosed` audit event are stored in the existing `incidents.diagnosis` JSON field and `audit_entries` table. No schema migration is needed for this phase; Phase 2's diagnosis JSON column is reused. Use `GET /incidents/{incident_id}/diagnosis` to read the stored Phase 4 diagnosis. A missing or older Phase 2-only diagnosis returns HTTP 404 on that endpoint, while remaining available through `GET /incidents/{incident_id}`.

### Test the backend

From `backend/`, run `python -m pytest -q`. Gemini tests use mock SDK clients and do not require an API key or make billable requests. Existing Phase 1–3 API and safety tests run in the same suite.
## Phase 5: simulated recovery

`POST /incidents/{incident_id}/recover` runs the recovery manager for an incident. Recovery is simulated locally; it does not contact production services or change real workflow data.

For a timeout incident:

```powershell
$simulation = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/workflows/simulate' -ContentType 'application/json' -Body '{"scenario":"inventory_timeout"}'
$incidentId = $simulation.incident.id
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/incidents/$incidentId/recover" -ContentType 'application/json' -Body '{}'
```

For an invalid-input incident, provide the simulated payload to preview supported corrections:

```powershell
$simulation = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/workflows/simulate' -ContentType 'application/json' -Body '{"scenario":"invalid_input"}'
$incidentId = $simulation.incident.id
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/incidents/$incidentId/recover" -ContentType 'application/json' -Body '{"input_data":{"sku":" sku-100 ","quantity":"2"}}'
```

Input-correction and workflow-reset previews do not modify the supplied data or state. Medium-risk actions remain pending human approval.

List recovery actions with `GET /incidents/{incident_id}/recovery-actions`. To see recovery execution and preview audit events, retrieve the incident with `GET /incidents/{incident_id}`.

## Phase 6: workflow orchestration

`POST /workflows/orchestrate` runs the complete simulated pipeline:

1. **Detect** a simulated workflow failure and create an incident.
2. **Diagnose** the incident with the configured Gemini provider or the offline rule-based fallback.
3. **Recover** through the Phase 5 manager and safety policy.
4. **Verify** a separate persisted post-recovery workflow attempt; a recovery response alone does not prove resolution.

Example:

```powershell
$result = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/workflows/orchestrate' -ContentType 'application/json' -Body '{"scenario":"inventory_timeout"}'
$result | ConvertTo-Json -Depth 10
```

The response contains the workflow run, incident, diagnosis, recovery result, verification result, and audit entries. An incident is marked resolved only when the Phase 5 execution audit and a separate persisted post-recovery workflow attempt both confirm success.

If recovery needs human approval, verification returns `AWAITING_APPROVAL` and the incident remains open. A failed or blocked recovery returns `FAILED` verification and also leaves the incident open. Input-correction and workflow-reset results are previews; they do not modify stored input or workflow state.

Optional `input_data` and `workflow_state` fields can be provided for recovery previews. For example:

```powershell
$result = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/workflows/orchestrate' -ContentType 'application/json' -Body '{"scenario":"invalid_input","input_data":{"sku":" sku-100 ","quantity":"2"}}'
$result.verification
$result.recovery.tool_preview
```

For an incident that already exists, use POST /orchestrator/incidents/{incident_id}/execute. Read its saved lifecycle with GET /orchestrator/incidents/{incident_id}/status and GET /orchestrator/incidents/{incident_id}/history. The execute request may include the Phase 5 input_data and workflow_state fields. Malformed incident IDs return 422, unknown incidents return 404, and duplicate executions return 409. Stage transitions are stored in SQLite.

PowerShell example for an existing incident:

```powershell
$simulation = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/workflows/simulate" -ContentType "application/json" -Body '{"scenario":"inventory_timeout"}'
$incidentId = $simulation.incident.id
$result = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/orchestrator/incidents/$incidentId/execute" -ContentType "application/json" -Body "{}"
$result | ConvertTo-Json -Depth 8
Invoke-RestMethod "http://127.0.0.1:8000/orchestrator/incidents/$incidentId/status"
Invoke-RestMethod "http://127.0.0.1:8000/orchestrator/incidents/$incidentId/history"
```

Runs awaiting approval return HTTP 202 with an approval ID. Approve through the existing /approvals/{approval_id}/approve endpoint, then call execute again to resume verification without repeating diagnosis or recovery.

The endpoints are local simulation only. They do not contact production workflows or services.

## Phase 8: React operations dashboard

The Next.js dashboard in `frontend/` uses the existing FastAPI API through a same-origin proxy. It provides an incident overview and filters, incident diagnosis and orchestration history, a simulated scenario runner, a human approval queue, and a safety audit view. Approval and recovery behavior continues to use the backend safety service.

### Run the dashboard (PowerShell)

Start the backend in one terminal from the repository root:

```powershell
Set-Location backend
python -m uvicorn app.main:app --reload
```

Start the frontend in a second terminal from the repository root:

```powershell
Set-Location frontend
npm ci
npm run dev
```

Open `http://localhost:3000`. The frontend proxies API requests to `http://127.0.0.1:8000` by default. To use another backend address, set `REACT_API_URL` before starting Next.js, for example `$env:REACT_API_URL = 'http://127.0.0.1:8001'`.

Run frontend checks from `frontend/`:

```powershell
npm run lint
npm run build
```

The dashboard and backend recovery flows are local simulations. The frontend package currently has lint and production-build checks; its API behavior is verified through the existing backend tests and manual dashboard scenarios.
