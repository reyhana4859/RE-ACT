export type IncidentStatus = "open" | "investigating" | "resolved" | "closed";
export type IncidentSeverity = "low" | "medium" | "high" | "critical";
export type IncidentFilter = IncidentStatus | "all";
export type FailureScenario = "inventory_timeout" | "invalid_input" | "repeated_failure";

export type IncidentDiagnosis = {
  failure_category?: string;
  category?: string;
  root_cause?: string;
  summary?: string;
  evidence?: string[];
  confidence_score?: number;
  confidence?: number;
  recommended_action?: string;
  explanation?: string;
  requires_human_review?: boolean;
  provider?: string;
  diagnosed_at?: string;
};

export type AuditEntry = {
  id: string;
  created_at: string;
  event_type: string;
  actor: string;
  details: string;
  event_data: Record<string, unknown>;
};

export type Incident = {
  id: string;
  created_at: string;
  title: string;
  description: string;
  severity: IncidentSeverity;
  status: IncidentStatus;
  scenario: string;
  diagnosis?: IncidentDiagnosis | null;
};

export type IncidentDetail = Incident & {
  audit_entries: AuditEntry[];
};

export type IncidentListResponse = {
  items: Incident[];
  total: number;
  limit: number;
  offset: number;
};

export type OrchestrationResponse = {
  incident_id: string;
  execution_id: string;
  status: string;
  detection_result?: { detected: boolean; eligible: boolean; reason: string } | null;
  diagnosis_result?: IncidentDiagnosis | null;
  selected_recovery_action?: string | null;
  recovery_execution_result?: {
    status?: string;
    attempts?: number;
    result?: string;
    escalation_required?: boolean;
  } | null;
  verification_result?: {
    status: string;
    workflow_status: string | null;
    attempt_count: number | null;
    verified: boolean;
    reason: string;
  } | null;
  final_incident_status?: string | null;
  escalation?: { required: boolean; reason?: string | null; approval_id?: string | null } | null;
};

export type OrchestrationHistoryItem = {
  id: string;
  stage: string | null;
  previous_status: string | null;
  new_status: string | null;
  timestamp: string;
  reason: string | null;
  stage_result: Record<string, unknown>;
};

export type OrchestrationHistory = {
  incident_id: string;
  execution_id: string;
  items: OrchestrationHistoryItem[];
  total: number;
};


export type Approval = {
  id: string;
  incident_id: string;
  recovery_action_id: string;
  status: "pending" | "approved" | "rejected";
  requested_at: string;
  decided_at: string | null;
  decided_by: string | null;
  note: string;
};

export type RecoveryAction = {
  id: string;
  incident_id: string;
  action_type: string;
  status: string;
  result: string;
  risk_level: string;
  decision: string;
  reason: string;
  executed_at: string | null;
};

export type ApprovalQueueItem = {
  approval: Approval;
  incident: Incident | null;
  action: RecoveryAction | null;
};

export type ApprovalDecisionResponse = {
  approval: Approval;
  recovery_action: RecoveryAction;
};

export type SafetyAuditRecord = {
  id: string;
  incident_id: string;
  proposed_action: string;
  risk_level: string;
  decision: string;
  reason: string;
  timestamp: string;
  actor: string;
};

export type SafetyAuditResponse = {
  items: SafetyAuditRecord[];
  total: number;
  limit: number;
  offset: number;
};
const apiPrefix = "/api/backend";

async function readResponse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    const detail =
      typeof body === "object" &&
      body !== null &&
      "detail" in body &&
      typeof body.detail === "string"
        ? body.detail
        : `The API returned HTTP ${response.status}.`;
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export async function getIncidents(
  status: IncidentFilter,
): Promise<IncidentListResponse> {
  const query = new URLSearchParams({ limit: "50" });
  if (status !== "all") query.set("status", status);

  const response = await fetch(`${apiPrefix}/incidents?${query.toString()}`, {
    cache: "no-store",
  });
  return readResponse<IncidentListResponse>(response);
}

export async function getIncidentDetail(id: string): Promise<IncidentDetail> {
  const response = await fetch(`${apiPrefix}/incidents/${encodeURIComponent(id)}`, {
    cache: "no-store",
  });
  return readResponse<IncidentDetail>(response);
}

export async function getOrchestrationStatus(
  id: string,
): Promise<OrchestrationResponse | null> {
  const response = await fetch(
    `${apiPrefix}/orchestrator/incidents/${encodeURIComponent(id)}/status`,
    { cache: "no-store" },
  );
  if (response.status === 404) return null;
  return readResponse<OrchestrationResponse>(response);
}

export async function getOrchestrationHistory(
  id: string,
): Promise<OrchestrationHistory | null> {
  const response = await fetch(
    `${apiPrefix}/orchestrator/incidents/${encodeURIComponent(id)}/history?limit=100`,
    { cache: "no-store" },
  );
  if (response.status === 404) return null;
  return readResponse<OrchestrationHistory>(response);
}
export async function createSimulatedIncident(scenario: FailureScenario): Promise<Incident> {
  const response = await fetch(`${apiPrefix}/workflows/simulate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ scenario }),
  });
  const result = await readResponse<{ incident: Incident }>(response);
  return result.incident;
}

export async function executeOrchestration(id: string): Promise<OrchestrationResponse> {
  const response = await fetch(
    `${apiPrefix}/orchestrator/incidents/${encodeURIComponent(id)}/execute`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    },
  );
  return readResponse<OrchestrationResponse>(response);
}
export async function getApprovalQueue(): Promise<{ items: ApprovalQueueItem[]; total: number }> {
  const response = await fetch(`${apiPrefix}/approvals?status=pending&limit=20`, {
    cache: "no-store",
  });
  const result = await readResponse<{ items: Approval[]; total: number }>(response);
  const incidentIds = [...new Set(result.items.map((item) => item.incident_id))];

  const contextEntries = await Promise.all(
    incidentIds.map(async (incidentId) => {
      const [incident, actionResponse] = await Promise.all([
        getIncidentDetail(incidentId).catch(() => null),
        getRecoveryActions(incidentId).catch(() => []),
      ]);
      return [incidentId, { incident, actions: actionResponse }] as const;
    }),
  );
  const contextByIncident = new Map(contextEntries);

  return {
    total: result.total,
    items: result.items.map((approval) => {
      const context = contextByIncident.get(approval.incident_id);
      return {
        approval,
        incident: context?.incident ?? null,
        action: context?.actions.find((item) => item.id === approval.recovery_action_id) ?? null,
      };
    }),
  };
}

export async function getRecoveryActions(incidentId: string): Promise<RecoveryAction[]> {
  const response = await fetch(
    `${apiPrefix}/incidents/${encodeURIComponent(incidentId)}/recovery-actions?limit=100`,
    { cache: "no-store" },
  );
  const result = await readResponse<{ items: RecoveryAction[] }>(response);
  return result.items;
}

export async function decideApproval(
  approvalId: string,
  decision: "approve" | "reject",
  actor: string,
  note: string,
): Promise<ApprovalDecisionResponse> {
  const response = await fetch(`${apiPrefix}/approvals/${encodeURIComponent(approvalId)}/${decision}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ actor, note }),
  });
  return readResponse<ApprovalDecisionResponse>(response);
}
export async function getSafetyAudit(
  incidentId: string,
  offset: number,
): Promise<SafetyAuditResponse> {
  const query = new URLSearchParams({ limit: "50", offset: String(offset) });
  if (incidentId.trim()) query.set("incident_id", incidentId.trim());
  const response = await fetch(`${apiPrefix}/safety/audit?${query.toString()}`, {
    cache: "no-store",
  });
  return readResponse<SafetyAuditResponse>(response);
}
export async function getApprovalById(approvalId: string): Promise<Approval | null> {
  const statuses: Approval["status"][] = ["pending", "approved", "rejected"];
  const matches = await Promise.all(
    statuses.map(async (status) => {
      const query = new URLSearchParams({ status, limit: "100" });
      const response = await fetch(`${apiPrefix}/approvals?${query.toString()}`, {
        cache: "no-store",
      });
      const result = await readResponse<{ items: Approval[] }>(response);
      return result.items.find((approval) => approval.id === approvalId) ?? null;
    }),
  );
  return matches.find((approval): approval is Approval => approval !== null) ?? null;
}