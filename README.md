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

The React/Next.js frontend will be built later.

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
