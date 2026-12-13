import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import IncidentsDashboard from "./incidents-dashboard";
import IncidentDetail from "./incident-detail";
import ApprovalsDashboard from "./approvals-dashboard";
import * as api from "@/lib/api";

vi.mock("@/lib/api", () => ({
  getIncidents: vi.fn(),
  createSimulatedIncident: vi.fn(),
  executeOrchestration: vi.fn(),
  getIncidentDetail: vi.fn(),
  getOrchestrationStatus: vi.fn(),
  getOrchestrationHistory: vi.fn(),
  getApprovalById: vi.fn(),
  getApprovalQueue: vi.fn(),
  decideApproval: vi.fn(),
}));

const incident = {
  id: "incident-12345678",
  created_at: "2026-12-13T10:00:00Z",
  title: "Inventory service timeout",
  description: "Simulated inventory request timed out.",
  severity: "high" as const,
  status: "resolved" as const,
  scenario: "inventory_timeout",
  diagnosis: null,
};

const listResponse = { items: [incident], total: 1, limit: 50, offset: 0 };

const queueItem = {
  approval: {
    id: "approval-1", incident_id: incident.id, recovery_action_id: "action-1",
    status: "pending" as const, requested_at: "2026-12-13T10:00:00Z",
    decided_at: null, decided_by: null, note: "",
  },
  incident: { ...incident, status: "open" as const },
  action: {
    id: "action-1", incident_id: incident.id, action_type: "SKIP_INVALID_RECORD",
    status: "pending_approval", result: "", risk_level: "MEDIUM",
    decision: "PENDING_APPROVAL", reason: "A reviewer must approve this simulated change.",
    executed_at: null,
  },
};

describe("RE:ACT operations dashboards", () => {
  beforeEach(() => {
    vi.mocked(api.getIncidents).mockResolvedValue(listResponse);
    vi.mocked(api.createSimulatedIncident).mockResolvedValue(incident);
    vi.mocked(api.executeOrchestration).mockResolvedValue({
      incident_id: incident.id, execution_id: "execution-1", status: "RESOLVED",
      selected_recovery_action: "RETRY_WORKFLOW", final_incident_status: "resolved",
      verification_result: {
        status: "verified", workflow_status: "succeeded", attempt_count: 2,
        verified: true, reason: "Workflow state verified.",
      },
    });
    vi.mocked(api.getIncidentDetail).mockResolvedValue({
      ...incident,
      diagnosis: {
        failure_category: "TIMEOUT", root_cause: "The simulated inventory service did not respond.",
        evidence: ["Simulated timeout observed."], confidence_score: 88,
        recommended_action: "RETRY_WORKFLOW", provider: "RULE_BASED_FALLBACK",
      },
      audit_entries: [],
    });
    vi.mocked(api.getOrchestrationStatus).mockResolvedValue({
      incident_id: incident.id, execution_id: "execution-1", status: "RESOLVED",
      selected_recovery_action: "RETRY_WORKFLOW", final_incident_status: "resolved",
      diagnosis_result: {
        failure_category: "TIMEOUT", root_cause: "The simulated inventory service did not respond.",
        evidence: ["Simulated timeout observed."], confidence_score: 88,
        recommended_action: "RETRY_WORKFLOW", provider: "RULE_BASED_FALLBACK",
      },
      recovery_execution_result: { status: "succeeded" },
      verification_result: {
        status: "verified", workflow_status: "succeeded", attempt_count: 2,
        verified: true, reason: "Persisted workflow status is succeeded.",
      },
    });
    vi.mocked(api.getOrchestrationHistory).mockResolvedValue({
      incident_id: incident.id, execution_id: "execution-1", items: [], total: 0,
    });
    vi.mocked(api.getApprovalById).mockResolvedValue(null);
    vi.mocked(api.getApprovalQueue).mockResolvedValue({ items: [queueItem], total: 1 });
    vi.mocked(api.decideApproval).mockResolvedValue({
      approval: { ...queueItem.approval, status: "approved", decided_by: "operator" },
      recovery_action: { ...queueItem.action, status: "succeeded", result: "Simulated action approved." },
    });
    vi.stubGlobal("confirm", vi.fn(() => true));
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("renders the dashboard, incident listing, and opens the incident link", async () => {
    render(<IncidentsDashboard />);
    expect(await screen.findByRole("heading", { name: "Operations overview" })).toBeInTheDocument();
    expect(await screen.findByText("Inventory service timeout")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Inventory service timeout/ })).toHaveAttribute(
      "href", `/incidents/${incident.id}`,
    );
    expect(screen.getByText("API connected")).toBeInTheDocument();
  });

  it("shows loading, empty, and API error states on the overview", async () => {
    let finish!: (value: typeof listResponse) => void;
    vi.mocked(api.getIncidents).mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
    const view = render(<IncidentsDashboard />);
    expect(screen.getByText("Checking API")).toBeInTheDocument();
    finish({ items: [], total: 0, limit: 50, offset: 0 });
    expect(await screen.findByText("No incidents found")).toBeInTheDocument();
    view.unmount();

    vi.mocked(api.getIncidents).mockRejectedValueOnce(new Error("Backend is offline"));
    render(<IncidentsDashboard />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Backend is offline");
    expect(screen.getByText("API unavailable")).toBeInTheDocument();
  });

  it("runs a simulated scenario and displays its verified recovery status", async () => {
    render(<IncidentsDashboard />);
    await screen.findByRole("heading", { name: "Operations overview" });
    fireEvent.click(screen.getByRole("button", { name: "Run scenario" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Recovery verified");
    expect(api.createSimulatedIncident).toHaveBeenCalledWith("inventory_timeout");
    expect(api.executeOrchestration).toHaveBeenCalledWith(incident.id);
  });

  it("renders incident detail diagnosis and verified recovery state", async () => {
    render(<IncidentDetail incidentId={incident.id} />);
    expect(await screen.findByText("The simulated inventory service did not respond.")).toBeInTheDocument();
    expect(screen.getByText("RULE BASED FALLBACK")).toBeInTheDocument();
    expect(screen.getAllByText("RETRY_WORKFLOW").length).toBeGreaterThan(1);
    expect(screen.getByText("State verified")).toBeInTheDocument();
  });

  it("shows incident detail errors and allows retry", async () => {
    vi.mocked(api.getIncidentDetail).mockRejectedValueOnce(new Error("Incident unavailable"));
    render(<IncidentDetail incidentId={incident.id} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Incident unavailable");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("The simulated inventory service did not respond.")).toBeInTheDocument();
  });

  it.each(["approve", "reject"] as const)("records an %s action from the approval queue", async (decision) => {
    vi.mocked(api.getApprovalQueue)
      .mockResolvedValueOnce({ items: [queueItem], total: 1 })
      .mockResolvedValueOnce({ items: [], total: 0 });
    vi.mocked(api.decideApproval).mockResolvedValueOnce({
      approval: {
        ...queueItem.approval,
        status: decision === "approve" ? "approved" : "rejected",
        decided_by: "operator",
      },
      recovery_action: {
        ...queueItem.action,
        status: decision === "approve" ? "succeeded" : "rejected",
        result: decision === "approve" ? "Simulated action approved." : "Action rejected by operator.",
      },
    });
    render(<ApprovalsDashboard />);
    expect(await screen.findByText("SKIP_INVALID_RECORD")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Operator name or ID"), { target: { value: "operator" } });
    fireEvent.click(screen.getByRole("button", { name: decision === "approve" ? "Approve simulated action" : "Reject" }));
    await waitFor(() => expect(api.decideApproval).toHaveBeenCalledWith(
      "approval-1", decision, "operator", "",
    ));
    expect(await screen.findByRole("status")).toHaveTextContent(
      decision === "approve" ? "Approval recorded" : "Action rejected",
    );
  });

  it("shows approval queue loading, empty, and error states", async () => {
    let finish!: (value: { items: typeof queueItem[]; total: number }) => void;
    vi.mocked(api.getApprovalQueue).mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
    const view = render(<ApprovalsDashboard />);
    expect(screen.getByText("Loading pending requests…")).toBeInTheDocument();
    finish({ items: [], total: 0 });
    expect(await screen.findByText("No pending approvals")).toBeInTheDocument();
    view.unmount();

    vi.mocked(api.getApprovalQueue).mockRejectedValueOnce(new Error("Approval service offline"));
    render(<ApprovalsDashboard />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Approval service offline");
  });
});
