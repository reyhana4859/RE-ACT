# Safety and Recovery Controls

## Operating boundary

RE:ACT is a local hackathon simulation. No recovery action calls production services or changes live workflow data. The optional Gemini request is used for diagnosis only. Leave GEMINI_API_KEY empty for the offline demo.

The local API does not authenticate users or bind an approval to a verified identity. The approval endpoint requires an explicit, single-use decision but trusts the caller-supplied actor string. Keep the API on localhost and do not use it as a production approval system.

## Recovery allowlist

Only these candidate actions are recognized:

| Action | Risk | Supported scenario | Policy result |
| --- | --- | --- | --- |
| RETRY_WORKFLOW | LOW | inventory_timeout, repeated_failure | May run automatically after all checks pass |
| RESTART_SIMULATED_SERVICE | MEDIUM | inventory_timeout | Human approval required |
| RESET_SIMULATED_CONNECTION | MEDIUM | inventory_timeout | Human approval required |
| SKIP_INVALID_RECORD | MEDIUM | invalid_input | Human approval required |

The policy evaluates normalized action names against this explicit list. A known action proposed for an unsupported scenario is blocked. Unknown actions are treated as HIGH risk and blocked. Destructive-name markers are blocked.

## Limits and decisions

Defaults from backend/.env.example:

- At most 3 accepted retry actions per incident.
- At most 5 accepted recovery proposals per incident.
- A 30-second cooldown between accepted actions.

These values can be adjusted with MAX_RECOVERY_RETRIES, MAX_RECOVERY_ACTIONS_PER_INCIDENT, and RECOVERY_COOLDOWN_SECONDS. A pending approval counts toward the accepted action cap. A blocked decision does not. A repeated decision for the same approval returns HTTP 409.

Policy outcomes:

- ALLOWED: allowlisted, compatible LOW-risk candidate that passes the quota and cooldown checks. A policy-only recommendation still may be recorded without execution by diagnosis routes.
- PENDING_APPROVAL: compatible MEDIUM-risk candidate that has passed the other checks; it is stored without execution until a person decides.
- BLOCKED: unknown, destructive, incompatible, over-limit, cooling-down, or high-risk candidate.

## Approval checks

An approval decision is accepted only while the approval is pending and its recovery action is still pending approval. Approve/reject routes are single-use. An approval records the actor, decision time, note, and audit events. Approval resumes the simulated lifecycle; it does not bypass post-recovery verification.

A rejected approval records the rejection, leaves the workflow unexecuted, and cannot mark the incident resolved. A successful approval does not itself mark the incident resolved; the persisted workflow attempt must pass verification.

## Verification and truthful status

A recovery result is never used alone as proof of resolution. The orchestrator persists a separate workflow execution after simulated recovery and reads the database state to verify it. It resolves an incident only when verification returns verified=true. Failed recovery is escalated and does not enter successful verification. Failed verification leaves the incident open. Inconclusive evidence stays under investigation or requires review.

## Data handling

Before optional Gemini diagnosis, the investigator sanitizes recent log data and bounds the context. The sanitizer masks common key names and assignments, bearer tokens, URL passwords, and email addresses. Gemini responses are schema-validated and sanitized again. Provider exception messages are omitted from API responses and logs use safe error-type labels.

Sanitization is a best-effort set of patterns, not a general-purpose secret scanner or guarantee. Do not put real customer data, production logs, or credentials into simulated incident fields. Keep any local .env untracked. The checked-in backend/.env.example uses an empty API-key placeholder.

## Audit

Safety decisions, approvals, simulated executions, and orchestration stage transitions are stored in SQLite. Inspect them with GET /safety/audit, GET /incidents/{id}, and GET /orchestrator/incidents/{id}/history. The audit API is read-only.

## Security test coverage

The backend suite includes checks for allowlisting, unsupported and destructive actions, retry/action limits, cooldown, approval one-time behavior, rejection without execution, post-recovery verification, failed recovery, database failures, masked diagnosis evidence, and no-key/invalid-provider fallback. Run the actual tests before a release; no test result is implied by this document.
