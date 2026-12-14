# API Reference

FastAPI serves interactive OpenAPI documentation at http://127.0.0.1:8000/docs, ReDoc at /redoc, and the schema at /openapi.json. The frontend sends same-origin requests to /api/backend/*; Next.js rewrites those requests to the backend.

## Endpoint overview

| Method and path | Purpose |
| --- | --- |
| GET / | Service name and API docs path |
| GET /health | Health response |
| POST /workflows/simulate | Create a deterministic simulated workflow failure and incident |
| POST /workflows/orchestrate | Simulate, diagnose, recover, and verify in one request |
| GET /incidents | List incidents; optional status, limit, and offset |
| GET /incidents/{incident_id} | Incident detail with saved audit entries |
| POST /incidents/{incident_id}/diagnose | Diagnose and safety-check a recommendation without executing it |
| GET /incidents/{incident_id}/diagnosis | Read the latest structured diagnosis |
| POST /incidents/{incident_id}/recover | Run the Phase 5 policy-gated simulated recovery flow |
| POST /incidents/{incident_id}/recovery-actions/evaluate | Evaluate a candidate action through the safety policy |
| GET /incidents/{incident_id}/recovery-actions | List recovery actions |
| GET /approvals | List approvals; optional status, limit, and offset |
| POST /approvals/{approval_id}/approve | Approve one pending medium-risk action |
| POST /approvals/{approval_id}/reject | Reject one pending medium-risk action |
| GET /safety/audit | List policy decision audit rows; optional incident_id, limit, and offset |
| POST /orchestrator/incidents/{incident_id}/execute | Start or resume persisted orchestration |
| GET /orchestrator/incidents/{incident_id}/status | Read the latest orchestration result |
| GET /orchestrator/incidents/{incident_id}/history | Read saved orchestration stages |

## Scenario input

POST /workflows/simulate accepts one of inventory_timeout, invalid_input, or repeated_failure. Requests reject unknown fields. A workflow_name may be supplied, with a maximum length of 200 characters.

```json
{
  "scenario": "inventory_timeout",
  "workflow_name": "inventory-sync"
}
```

POST /workflows/orchestrate accepts the same fields and optional input_data or workflow_state JSON objects for recovery previews.

## Example: complete timeout lifecycle

```powershell
$result = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/workflows/orchestrate' -ContentType 'application/json' -Body '{"scenario":"inventory_timeout"}'
$result | ConvertTo-Json -Depth 8
```

The response includes workflow, incident, diagnosis, recovery, verification, and audit entries. With Gemini unconfigured, provider is RULE_BASED_FALLBACK. A workflow is resolved only if the saved verification result is verified.

## Existing incident orchestration

Create an incident first:

```powershell
$created = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/workflows/simulate' -ContentType 'application/json' -Body '{"scenario":"inventory_timeout"}'
$incidentId = $created.incident.id
```

Then start the lifecycle:

```powershell
$run = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/orchestrator/incidents/$incidentId/execute" -ContentType 'application/json' -Body '{}'
$run | ConvertTo-Json -Depth 8
Invoke-RestMethod "http://127.0.0.1:8000/orchestrator/incidents/$incidentId/status"
Invoke-RestMethod "http://127.0.0.1:8000/orchestrator/incidents/$incidentId/history"
```

A pending human approval is returned as HTTP 202 with the current lifecycle result and an approval ID. Approve or reject using the dedicated approval endpoint. Call execute again to resume an approved lifecycle at verification.

## Recovery and approval

POST /incidents/{incident_id}/recovery-actions/evaluate accepts an action_type. The API normalizes it and applies the policy. Low-risk eligible proposals may execute a local simulation. Medium-risk proposals create a pending approval and do not execute. A sample request is:

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/incidents/$incidentId/recovery-actions/evaluate" -ContentType 'application/json' -Body '{"action_type":"RETRY_WORKFLOW"}'
```

Approval decisions require a nonblank actor (1–100 characters) and accept an optional note (up to 1,000 characters):

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/approvals/$approvalId/approve" -ContentType 'application/json' -Body '{"actor":"demo-operator","note":"Reviewed simulated action"}'
```

## Common response codes

| Code | Meaning |
| --- | --- |
| 200 | Read or action request completed |
| 201 | A simulation, diagnosis policy evaluation, or recovery proposal was created |
| 202 | Existing orchestration is waiting for human approval |
| 404 | Incident, approval, diagnosis, or orchestration record was not found |
| 409 | Duplicate execution, reused approval, or invalid resume state |
| 422 | Request body, query value, or incident identifier failed validation |
| 500 | Unexpected server error; response detail is sanitized |

Query list endpoints accept limit values from 1 to 100 and nonnegative offsets. Unknown status and scenario values are rejected by schema validation. Invalid bodies return FastAPI validation detail; unexpected server failures return a generic message.
