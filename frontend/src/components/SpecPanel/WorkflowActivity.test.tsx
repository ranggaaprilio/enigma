import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useEffect, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PhaseStepper } from "./PhaseStepper";
import { useWorkflow } from "./useWorkflow";
import { WorkflowActivity } from "./WorkflowActivity";
import {
  ApiError,
  approveSpecPhase,
  approveSpecQa,
  approveVerificationRun,
  getSpecArtifact,
  getSpecWorkflow,
  getVerificationRun,
  listAgentRequests,
  listSpecWorkflows,
  listVerificationRuns,
  openSpecPullRequest,
  retrySpecQa,
  runSpecPhase,
  stopSpecPhase,
  stopVerificationRun,
  verifySpecImplement,
  type VerificationRunDetailResponse,
  type SpecPhaseName,
  type SpecPhaseResponse,
  type SpecPhaseStatus,
  type SpecWorkflowResponse,
  type WorkspaceResponse,
} from "../../lib/api";

vi.mock("../../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../lib/api")>();
  return {
    ...actual,
    listSpecWorkflows: vi.fn(),
    getSpecWorkflow: vi.fn(),
    getSpecArtifact: vi.fn(),
    listSpecArtifacts: vi.fn().mockResolvedValue({ phase: "plan", items: [] }),
    getAnalyzeQuestions: vi.fn().mockResolvedValue({ phase: "analyze", items: [] }),
    submitAnalyzeAnswers: vi.fn(),
    approveSpecPhase: vi.fn(),
    approveSpecQa: vi.fn(),
    retrySpecQa: vi.fn(),
    requestSpecChanges: vi.fn(),
    runSpecPhase: vi.fn(),
    listVerificationRuns: vi.fn().mockResolvedValue([]),
    getVerificationRun: vi.fn(),
    approveVerificationRun: vi.fn(),
    rejectVerificationRun: vi.fn(),
    stopVerificationRun: vi.fn(),
    stopSpecPhase: vi.fn(),
    listAgentRequests: vi.fn().mockResolvedValue([]),
    verifySpecImplement: vi.fn(),
    openSpecPullRequest: vi.fn(),
  };
});

const PHASE_ORDER: SpecPhaseName[] = [
  "constitution",
  "specify",
  "clarify",
  "plan",
  "analyze",
  "tasks",
  "implement",
];

const workspace = {
  id: "3e15be87-2551-4d70-b972-33fdf68c49eb",
  name: "Demo",
} as WorkspaceResponse;

function makePhases(overrides: Partial<Record<SpecPhaseName, SpecPhaseStatus>>): SpecPhaseResponse[] {
  return PHASE_ORDER.map((phase, index) => ({
    id: `phase-${index}`,
    workflow_id: "wf-1",
    phase,
    status: overrides[phase] ?? "pending",
    artifact_path: null,
    agent_run_id: null,
    reviewed_by: null,
    reviewed_at: null,
    review_notes: null,
    attempt: 1,
    created_at: "2026-06-27T00:00:00Z",
    updated_at: "2026-06-27T00:00:00Z",
  }));
}

function makeWorkflow(
  currentPhase: SpecPhaseName,
  overrides: Partial<Record<SpecPhaseName, SpecPhaseStatus>>,
): SpecWorkflowResponse {
  return {
    id: "wf-1",
    workspace_id: workspace.id,
    user_id: "user-1",
    feature_name: "Add SSO login",
    feature_slug: "001-add-sso-login",
    description: "We need SSO",
    branch: "001-add-sso-login",
    spec_dir: "specs/001-add-sso-login",
    worktree_path: "worktrees/001-add-sso-login",
    status: "awaiting_review",
    current_phase: currentPhase,
    created_at: "2026-06-27T00:00:00Z",
    updated_at: "2026-06-27T00:00:00Z",
    phases: makePhases(overrides),
  };
}

/**
 * Plan 14 E4: a planned work item as the Floor page shows it: the phase stepper (above the
 * canvas) and the selected phase (the detail panel), sharing one `useWorkflow`. The harness loads
 * the workflow list like the page and selects the first; these cases were `SpecPanel`'s.
 */
function PlannedItem({ workspace }: { workspace: WorkspaceResponse }) {
  const [workflow, setWorkflow] = useState<SpecWorkflowResponse | null>(null);
  const [phase, setPhase] = useState<SpecPhaseName | null>(null);
  useEffect(() => {
    void listSpecWorkflows(workspace.id).then((items) => setWorkflow(items[0] ?? null));
  }, [workspace.id]);
  const api = useWorkflow({
    workspaceId: workspace.id,
    workflow,
    onUpdated: setWorkflow,
    onShowPhase: setPhase,
  });
  if (!api.workflow) return null;
  const shown = phase ?? api.workflow.current_phase;
  return (
    <>
      <PhaseStepper
        workflow={api.workflow}
        qaBeforeImplement={workspace.qa_before_implement ?? false}
        selected={shown}
        onSelect={setPhase}
      />
      <WorkflowActivity
        workspaceId={workspace.id}
        qaBeforeImplement={workspace.qa_before_implement ?? false}
        api={api}
        phase={shown}
      />
    </>
  );
}

describe("a planned work item (was SpecPanel)", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("shows a running implement phase's requests, totals and a Stop button (Plan 12 C8)", async () => {
    const workflow = makeWorkflow("implement", {
      plan: "approved",
      tasks: "approved",
      implement: "running",
    });
    workflow.status = "running";
    const implement = workflow.phases.find((phase) => phase.phase === "implement")!;
    implement.session_id = "22222222-2222-4222-8222-222222222222";
    implement.tokens_used = 1500;
    implement.estimated_cost = 0.012;
    vi.mocked(listSpecWorkflows).mockResolvedValue([workflow]);
    vi.mocked(getSpecWorkflow).mockResolvedValue(workflow);
    vi.mocked(listAgentRequests).mockResolvedValue([
      {
        id: "11111111-1111-4111-8111-111111111111",
        workspace_id: workspace.id,
        session_id: implement.session_id,
        from_run_id: "run-1",
        from_role: "developer",
        to_role: "devops",
        need: "Redis on 6379",
        status: "running",
        result: null,
        handler_run_id: null,
        answer_run_id: null,
        created_at: "2026-12-06T00:00:00Z",
        resolved_at: null,
        answered_at: null,
      },
    ]);
    vi.mocked(stopSpecPhase).mockResolvedValue({ ...implement, status: "error" });
    const user = userEvent.setup();

    render(<PlannedItem workspace={workspace} />);

    expect(await screen.findByText("Redis on 6379")).toBeInTheDocument();
    expect(screen.getByText("1,500 tokens · $0.0120")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /stop/i }));
    await waitFor(() =>
      expect(stopSpecPhase).toHaveBeenCalledWith(workspace.id, "wf-1", "implement"),
    );
  });

  it("renders the full phase stepper, the current phase marked", async () => {
    vi.mocked(listSpecWorkflows).mockResolvedValue([
      makeWorkflow("specify", { specify: "awaiting_review" }),
    ]);
    vi.mocked(getSpecArtifact).mockResolvedValue({
      phase: "specify",
      path: "specs/001-add-sso-login/spec.md",
      content: "# Spec",
    });

    render(<PlannedItem workspace={workspace} />);

    await waitFor(() => expect(screen.getAllByText("Add SSO login").length).toBeGreaterThan(0));
    for (const label of ["Constitution", "Specify", "Clarify", "Plan", "Analyze", "Tasks", "Implement"]) {
      expect(screen.getAllByText(label).length).toBeGreaterThan(0);
    }
    const nav = screen.getByRole("navigation", { name: "Phases" });
    const current = nav.querySelector('[aria-current="step"]');
    expect(current).toHaveAccessibleName("Specify, waiting for review");
    expect(current).toHaveAttribute("aria-pressed", "true");
  });

  it("hard-blocks the implement Run button until plan and tasks are approved", async () => {
    vi.mocked(listSpecWorkflows).mockResolvedValue([
      makeWorkflow("implement", { plan: "pending", tasks: "pending" }),
    ]);

    render(<PlannedItem workspace={workspace} />);

    await waitFor(() => expect(screen.getAllByText("Add SSO login").length).toBeGreaterThan(0));
    const runButton = screen.getByRole("button", { name: "Run" });
    expect(runButton).toBeDisabled();
    // A disabled button shows no tooltip, so the reason is text the button points at.
    expect(screen.getByText("Approve the plan and tasks phases first")).toBeVisible();
    expect(runButton).toHaveAccessibleDescription("Approve the plan and tasks phases first");
  });

  it("enables the implement Run button once plan and tasks are approved", async () => {
    vi.mocked(listSpecWorkflows).mockResolvedValue([
      makeWorkflow("implement", { plan: "approved", tasks: "approved" }),
    ]);

    render(<PlannedItem workspace={workspace} />);

    await waitFor(() => expect(screen.getAllByText("Add SSO login").length).toBeGreaterThan(0));
    expect(screen.getByRole("button", { name: "Run" })).toBeEnabled();
  });

  it("disables Run with a countdown when a phase run is rate limited", async () => {
    vi.mocked(listSpecWorkflows).mockResolvedValue([
      makeWorkflow("specify", { constitution: "approved", specify: "pending" }),
    ]);
    vi.mocked(runSpecPhase).mockRejectedValue(
      new ApiError("Too many requests. Please slow down.", 429, 20),
    );

    render(<PlannedItem workspace={workspace} />);

    await waitFor(() => expect(screen.getAllByText("Add SSO login").length).toBeGreaterThan(0));
    await userEvent.click(screen.getByRole("button", { name: "Run" }));

    const notice = "Too many requests. Please slow down. Retry in 20s.";
    expect(await screen.findByText(notice)).toBeInTheDocument();
    const runButton = screen.getByRole("button", { name: "Run" });
    // The notice is text on the page: a disabled button shows no tooltip.
    expect(runButton).toBeDisabled();
  });

  it("shows approve and request-changes controls for a phase awaiting review", async () => {
    vi.mocked(listSpecWorkflows).mockResolvedValue([
      makeWorkflow("plan", { specify: "approved", plan: "awaiting_review" }),
    ]);
    vi.mocked(getSpecArtifact).mockResolvedValue({
      phase: "plan",
      path: "specs/001-add-sso-login/plan.md",
      content: "# Plan",
    });

    render(<PlannedItem workspace={workspace} />);

    await waitFor(() => expect(screen.getAllByText("Add SSO login").length).toBeGreaterThan(0));
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /request changes/i })).toBeInTheDocument();
  });

  it("shows the next phase, with its Run button, after an approval", async () => {
    vi.mocked(listSpecWorkflows).mockResolvedValue([
      makeWorkflow("specify", { constitution: "completed", specify: "awaiting_review" }),
    ]);
    vi.mocked(getSpecArtifact).mockResolvedValue({
      phase: "specify",
      path: "specs/001-add-sso-login/spec.md",
      content: "# Spec",
    });
    vi.mocked(approveSpecPhase).mockResolvedValue({} as never);
    vi.mocked(getSpecWorkflow).mockResolvedValue({
      ...makeWorkflow("specify", { constitution: "completed", specify: "approved" }),
      updated_at: "2026-06-27T00:01:00Z",
    });

    render(<PlannedItem workspace={workspace} />);

    await userEvent.click(await screen.findByRole("button", { name: "Approve" }));

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Clarify, not run" })).toHaveAttribute("aria-pressed", "true"),
    );
    expect(screen.getByRole("button", { name: "Run" })).toBeEnabled();
  });

  describe("implement verification (Plan 3)", () => {
    function linkedRun(
      overrides: Partial<VerificationRunDetailResponse> = {},
    ): VerificationRunDetailResponse {
      return {
        id: "vr-1",
        workspace_id: workspace.id,
        plan_ref: "specs/001-add-sso-login/plan.md",
        status: "review",
        spec_workflow_id: "wf-1",
        source_agent_run_id: null,
        created_at: "2026-11-27T00:00:00Z",
        updated_at: "2026-11-27T00:01:00Z",
        evidence: [
          {
            id: "e1",
            kind: "test",
            status: "passed",
            detail: { command: "pytest -q", exit_code: 0, output: "3 passed", truncated: false },
            path: null,
            created_at: "2026-11-27T00:00:30Z",
          },
        ],
        ...overrides,
      };
    }

    function verifiedWorkflow(): SpecWorkflowResponse {
      return {
        ...makeWorkflow("implement", {
          plan: "approved",
          tasks: "approved",
          implement: "awaiting_review",
        }),
        verification: { test_command: "pytest -q", observe_port: null, max_iterations: 2 },
      };
    }

    it("gates implement through its verification evidence", async () => {
      vi.mocked(listSpecWorkflows).mockResolvedValue([verifiedWorkflow()]);
      vi.mocked(listVerificationRuns).mockResolvedValue([linkedRun()]);
      vi.mocked(getVerificationRun).mockResolvedValue(linkedRun());
      vi.mocked(approveVerificationRun).mockResolvedValue({ ...linkedRun(), status: "approved" });
      vi.mocked(getSpecWorkflow).mockResolvedValue(verifiedWorkflow());
      const user = userEvent.setup();

      render(<PlannedItem workspace={workspace} />);

      const evidence = await screen.findByRole("region", { name: "Evidence" });
      expect(listVerificationRuns).toHaveBeenCalledWith(workspace.id, 1, "wf-1");
      expect(evidence).toHaveTextContent("pytest -q");
      // One Approve only: the verification run's. The phase cannot be approved around it.
      const approveButtons = screen.getAllByRole("button", { name: "Approve" });
      expect(approveButtons).toHaveLength(1);
      await user.click(approveButtons[0]);

      await waitFor(() => expect(approveVerificationRun).toHaveBeenCalledWith(workspace.id, "vr-1"));
      expect(approveSpecPhase).not.toHaveBeenCalled();
    });

    it("can stop the implement verification while it runs", async () => {
      vi.mocked(listSpecWorkflows).mockResolvedValue([verifiedWorkflow()]);
      vi.mocked(listVerificationRuns).mockResolvedValue([linkedRun({ status: "testing" })]);
      vi.mocked(getVerificationRun).mockResolvedValue(linkedRun({ status: "testing" }));
      vi.mocked(stopVerificationRun).mockResolvedValue({ ...linkedRun(), status: "rejected" });
      vi.mocked(getSpecWorkflow).mockResolvedValue(verifiedWorkflow());
      const user = userEvent.setup();

      render(<PlannedItem workspace={workspace} />);

      await user.click(await screen.findByRole("button", { name: "Stop" }));
      await waitFor(() => expect(stopVerificationRun).toHaveBeenCalledWith(workspace.id, "vr-1"));
    });

    it("re-runs verification for implement awaiting review", async () => {
      vi.mocked(listSpecWorkflows).mockResolvedValue([verifiedWorkflow()]);
      vi.mocked(listVerificationRuns).mockResolvedValue([linkedRun({ status: "rejected" })]);
      vi.mocked(getVerificationRun).mockResolvedValue(linkedRun({ status: "rejected" }));
      vi.mocked(verifySpecImplement).mockResolvedValue({ ...linkedRun({ id: "vr-2", status: "planning" }) });
      const user = userEvent.setup();

      render(<PlannedItem workspace={workspace} />);

      await user.click(await screen.findByRole("button", { name: "Re-run verification" }));
      await waitFor(() => expect(verifySpecImplement).toHaveBeenCalledWith(workspace.id, "wf-1"));
    });
  });

  describe("pull request (Plan 4)", () => {
    const PR = { number: 12, url: "https://github.com/example/demo/pull/12", state: "open" };

    function completedWorkflow(overrides: Partial<SpecWorkflowResponse> = {}): SpecWorkflowResponse {
      return {
        ...makeWorkflow("implement", {
          plan: "approved",
          tasks: "approved",
          implement: "approved",
        }),
        status: "completed",
        ...overrides,
      };
    }

    it("opens a pull request for a completed workflow and then links it", async () => {
      vi.mocked(listSpecWorkflows).mockResolvedValue([completedWorkflow()]);
      vi.mocked(openSpecPullRequest).mockResolvedValue(PR);
      vi.mocked(getSpecWorkflow).mockResolvedValue(completedWorkflow({ pull_request: PR }));
      const user = userEvent.setup();

      render(<PlannedItem workspace={workspace} />);

      await user.click(await screen.findByRole("button", { name: "Open pull request" }));

      await waitFor(() => expect(openSpecPullRequest).toHaveBeenCalledWith(workspace.id, "wf-1"));
      const link = await screen.findByRole("link", { name: /PR #12/ });
      expect(link).toHaveAttribute("href", PR.url);
      expect(screen.queryByRole("button", { name: "Open pull request" })).not.toBeInTheDocument();
    });

    it("shows the linked pull request instead of the button", async () => {
      vi.mocked(listSpecWorkflows).mockResolvedValue([completedWorkflow({ pull_request: PR })]);

      render(<PlannedItem workspace={workspace} />);

      expect(await screen.findByRole("link", { name: /PR #12/ })).toHaveAttribute("href", PR.url);
      expect(screen.queryByRole("button", { name: "Open pull request" })).not.toBeInTheDocument();
    });

    it("shows why a pull request could not be opened", async () => {
      vi.mocked(listSpecWorkflows).mockResolvedValue([completedWorkflow()]);
      vi.mocked(openSpecPullRequest).mockRejectedValue(
        new ApiError("Connect repository credentials before running this operation", 409),
      );
      const user = userEvent.setup();

      render(<PlannedItem workspace={workspace} />);

      await user.click(await screen.findByRole("button", { name: "Open pull request" }));

      expect(
        await screen.findByText("Connect repository credentials before running this operation"),
      ).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Open pull request" })).toBeEnabled();
    });

    it("offers no pull request before the workflow is completed", async () => {
      vi.mocked(listSpecWorkflows).mockResolvedValue([
        makeWorkflow("specify", { specify: "awaiting_review" }),
      ]);

      render(<PlannedItem workspace={workspace} />);

      await waitFor(() => expect(screen.getAllByText("Add SSO login").length).toBeGreaterThan(0));
      expect(screen.queryByRole("button", { name: "Open pull request" })).not.toBeInTheDocument();
    });
  });

  describe("QA gate before implement (Plan 12 C4b)", () => {
    const qaWorkspace = { ...workspace, qa_before_implement: true } as WorkspaceResponse;
    const PROBES = [
      { method: "POST" as const, path: "/login", expect_status: 200, body: { user: "ada" } },
      { method: "GET" as const, path: "/me", expect_status: 200, headers: { "x-token": "***" } },
    ];

    function gated(
      qa: Partial<SpecWorkflowResponse>,
      phases: Partial<Record<SpecPhaseName, SpecPhaseStatus>> = {
        plan: "approved",
        tasks: "approved",
      },
    ): SpecWorkflowResponse {
      return { ...makeWorkflow("implement", phases), ...qa };
    }

    it("shows no QA card and leaves implement unlocked with the option off", async () => {
      vi.mocked(listSpecWorkflows).mockResolvedValue([gated({ qa_status: "none" })]);

      render(<PlannedItem workspace={workspace} />);

      expect(await screen.findByRole("button", { name: "Run" })).toBeEnabled();
      expect(screen.queryByRole("region", { name: "QA probes" })).not.toBeInTheDocument();
    });

    it("locks implement and lists the proposed probes until they are approved", async () => {
      const proposed = gated({ qa_status: "proposed", qa_probes: PROBES, qa_agent_run_id: "run-qa" });
      vi.mocked(listSpecWorkflows).mockResolvedValue([proposed]);
      vi.mocked(approveSpecQa).mockResolvedValue({ ...proposed, qa_status: "approved" });

      render(<PlannedItem workspace={qaWorkspace} />);

      const card = await screen.findByRole("region", { name: "QA probes" });
      expect(card).toHaveTextContent("Waiting for your approval");
      expect(card).toHaveTextContent("POST /login");
      expect(card).toHaveTextContent("expects 200");
      // What the owner approves is on the page: the body, and header names without values.
      expect(card).toHaveTextContent('body {"user":"ada"}');
      expect(card).toHaveTextContent("headers x-token");
      expect(card).not.toHaveTextContent("***");
      const run = screen.getByRole("button", { name: "Run" });
      expect(run).toBeDisabled();
      expect(run).toHaveAccessibleDescription("Approve the QA probes first");

      await userEvent.click(screen.getByRole("button", { name: "Approve probes" }));

      expect(approveSpecQa).toHaveBeenCalledWith(qaWorkspace.id, "wf-1", undefined, "run-qa");
      await waitFor(() => expect(screen.getByRole("button", { name: "Run" })).toBeEnabled());
      expect(card).toHaveTextContent("Approved");
    });

    it("sends an edited list with the index of each probe it kept", async () => {
      const proposed = gated({ qa_status: "proposed", qa_probes: PROBES, qa_agent_run_id: "run-qa" });
      vi.mocked(listSpecWorkflows).mockResolvedValue([proposed]);
      vi.mocked(approveSpecQa).mockResolvedValue({ ...proposed, qa_status: "approved" });

      render(<PlannedItem workspace={qaWorkspace} />);

      await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
      await userEvent.click(screen.getByRole("button", { name: "Remove probe 1" }));
      const path = screen.getByLabelText("Probe 1 path");
      await userEvent.clear(path);
      await userEvent.type(path, "/profile");
      await userEvent.click(screen.getByRole("button", { name: "Approve probes" }));

      expect(approveSpecQa).toHaveBeenCalledWith(qaWorkspace.id, "wf-1", [
        {
          method: "GET",
          path: "/profile",
          expect_status: 200,
          headers: { "x-token": "***" },
          index: 1,
        },
      ], "run-qa");
    });

    it("shows why a QA run left nothing and lets the owner run it again", async () => {
      const failed = gated({
        qa_status: "none",
        qa_note: "The QA run proposed no probes. Retry it, or switch the option off.",
      });
      vi.mocked(listSpecWorkflows).mockResolvedValue([failed]);
      vi.mocked(retrySpecQa).mockResolvedValue({
        ...failed,
        qa_status: "running",
        qa_note: null,
        qa_agent_run_id: "8f2c1a52-6f0e-4a8e-9f51-3f3c2b1a0d11",
      });

      render(<PlannedItem workspace={qaWorkspace} />);

      const card = await screen.findByRole("region", { name: "QA probes" });
      expect(card).toHaveTextContent("The QA run proposed no probes.");
      expect(screen.getByRole("button", { name: "Run" })).toBeDisabled();

      await userEvent.click(screen.getByRole("button", { name: "Run QA" }));

      expect(retrySpecQa).toHaveBeenCalledWith(qaWorkspace.id, "wf-1");
      await waitFor(() => expect(card).toHaveTextContent("QA is writing probes"));
      expect(screen.queryByRole("button", { name: /Run QA/ })).not.toBeInTheDocument();
    });

    it("does not block a workflow that already started implementing", async () => {
      const workflow = gated({ qa_status: "none" });
      workflow.phases = workflow.phases.map((phase) =>
        phase.phase === "implement" ? { ...phase, status: "error", agent_run_id: "run-9" } : phase,
      );
      vi.mocked(listSpecWorkflows).mockResolvedValue([workflow]);

      render(<PlannedItem workspace={qaWorkspace} />);

      expect(await screen.findByRole("button", { name: "Re-run" })).toBeEnabled();
    });

    it("blocks a workflow that implemented once its artifacts were rewritten", async () => {
      const workflow = gated({ qa_status: "none", qa_note: "The spec artifacts changed." });
      workflow.phases = workflow.phases.map((phase) =>
        phase.phase === "implement" ? { ...phase, status: "error", agent_run_id: "run-9" } : phase,
      );
      vi.mocked(listSpecWorkflows).mockResolvedValue([workflow]);

      render(<PlannedItem workspace={qaWorkspace} />);

      expect(await screen.findByRole("button", { name: "Re-run" })).toBeDisabled();
      expect(screen.getByRole("button", { name: "Run QA" })).toBeInTheDocument();
    });

    it("keeps approved probes that implement already ran with", async () => {
      const workflow = gated({ qa_status: "approved", qa_probes: PROBES });
      workflow.phases = workflow.phases.map((phase) =>
        phase.phase === "implement"
          ? { ...phase, status: "awaiting_review", agent_run_id: "run-9" }
          : phase,
      );
      vi.mocked(listSpecWorkflows).mockResolvedValue([workflow]);

      render(<PlannedItem workspace={qaWorkspace} />);

      const card = await screen.findByRole("region", { name: "QA probes" });
      expect(card).toHaveTextContent("Approved");
      expect(screen.queryByRole("button", { name: /Run QA/ })).not.toBeInTheDocument();
    });

    it("shows a refusal from the server as it is", async () => {
      const proposed = gated({ qa_status: "proposed", qa_probes: PROBES, qa_agent_run_id: "run-qa" });
      vi.mocked(listSpecWorkflows).mockResolvedValue([proposed]);
      vi.mocked(approveSpecQa).mockRejectedValue(
        new ApiError("There are no proposed QA probes to approve.", 409),
      );

      render(<PlannedItem workspace={qaWorkspace} />);

      await userEvent.click(await screen.findByRole("button", { name: "Approve probes" }));

      expect(
        await screen.findByText("There are no proposed QA probes to approve."),
      ).toBeInTheDocument();
    });
  });
});
