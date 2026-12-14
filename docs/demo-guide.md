# 3–5 Minute Hackathon Demo

## Demo goal

Show one fully verified, automatically permitted timeout recovery and one medium-risk action held for a human decision. All failures and actions are simulated. The demo requires no production service and no Gemini API call.

## Before the demo

1. Copy backend/.env.example to backend/.env.
2. Leave GEMINI_API_KEY empty. This selects the offline rule-based diagnosis.
3. Start the backend from backend/ and the frontend from frontend/ as described in the README.
4. Open http://localhost:3000 and confirm the dashboard says API connected.
5. Open a second PowerShell terminal for approval-path commands. Keep it pointed at the running local API.
6. Do not present real incident logs, credentials, or production data.

## Run of show

| Time | What to show | Narration |
| --- | --- | --- |
| 0:00–0:30 | Operations overview at / | “This dashboard is connected to a local FastAPI service and shows simulated incidents only.” |
| 0:30–1:30 | Choose inventory_timeout if needed and click Run scenario | “A timeout creates a persisted incident. With Gemini disabled, deterministic diagnosis identifies the timeout and proposes RETRY_WORKFLOW.” |
| 1:30–2:15 | Open the incident detail | Show diagnosis provider, selected action, separate workflow attempt, verification status, and resolved incident state. Explain that a recovery response alone cannot resolve it. |
| 2:15–3:30 | Create an invalid_input incident and send it through the API with preview data; open /approvals | “SKIP_INVALID_RECORD is medium risk, so it is held until an operator explicitly approves it.” |
| 3:30–4:30 | Approve the simulated action, resume orchestration, and show the result | Show the saved approval, execution event, verification result, and final status. If verification fails for this scenario, the incident remains open by design. |
| 4:30–5:00 | Open Safety audit and incident history | Show policy decision, approval decision, orchestration stages, and the final status. Close by restating that no production endpoint was contacted. |

The approval scenario can leave the incident open because verification is authoritative. Do not describe an unverified result as a successful recovery. The timeout scenario is the clean resolved path.

## Human approval path

Run this in PowerShell while the backend is available:

```powershell
$case = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/workflows/simulate' -ContentType 'application/json' -Body '{"scenario":"invalid_input"}'
$incidentId = $case.incident.id
$pending = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/orchestrator/incidents/$incidentId/execute" -ContentType 'application/json' -Body '{"input_data":{"sku":" sku-demo ","quantity":"2"}}'
$pending | ConvertTo-Json -Depth 8
$approvalId = $pending.escalation.approval_id
```

The response is HTTP 202 while approval is pending. In the browser, open /approvals, enter a demo operator name, and approve the simulated action. Or record the decision from PowerShell:

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/approvals/$approvalId/approve" -ContentType 'application/json' -Body '{"actor":"demo-operator","note":"Approved simulated demo action"}'
$resumed = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/orchestrator/incidents/$incidentId/execute" -ContentType 'application/json' -Body '{}'
$resumed | ConvertTo-Json -Depth 8
Invoke-RestMethod "http://127.0.0.1:8000/incidents/$incidentId"
Invoke-RestMethod "http://127.0.0.1:8000/orchestrator/incidents/$incidentId/history"
```

After approving in the dashboard, run the resume command in the second terminal. The approval page records the decision but does not automatically resume orchestration.

## Demo reset

Use a fresh local database file for a clean demo. Stop the backend before moving or removing backend/react.db, then restart it to create a new SQLite database. Do not use a database containing real operational data.

## Troubleshooting

- **API unavailable:** check that Uvicorn is running from backend/ on port 8000, then refresh the dashboard.
- **Frontend points at the wrong API:** unset REACT_API_URL or set it to the local backend URL before starting Next.js.
- **No Gemini diagnosis:** that is expected with an empty key; confirm the response says RULE_BASED_FALLBACK.
- **Approval action does not appear:** refresh /approvals after the pending request returns its approval ID.
- **Incident stays open:** inspect verification and audit history. The application only resolves incidents after successful persisted verification.
- **Avoiding paid calls:** keep GEMINI_API_KEY empty; backend tests use mock providers.
