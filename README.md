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
