import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { WorkspaceRoleContext } from "../../auth/context";
import type { AgentFloorResponse, SpecWorkflowResponse, WorkspaceResponse } from "../../lib/api";
import { WorkspacePathContext } from "../../lib/workspacePath";
import { FloorHomeView } from "./FloorHomeRoute";

const WS = "3e15be87-2551-4d70-b972-33fdf68c49eb";
const SESSION_ID = "a1b2c3d4-0000-4000-8000-000000000001";
const NEW_SESSION_ID = "a1b2c3d4-0000-4000-8000-000000000002";
const RUN_DEV = "b1b2c3d4-0000-4000-8000-000000000003";
const RUN_SETUP = "b1b2c3d4-0000-4000-8000-000000000004";
const WF_1 = "c1b2c3d4-0000-4000-8000-000000000005";
const WF_2 = "c1b2c3d4-0000-4000-8000-000000000006";

const workspace = {
  id: WS,
  name: "Demo",
  slug: "demo",
  status: "ready",
  viewer_role: "owner",
} as unknown as WorkspaceResponse;

const session = (id: string, title: string | null, updated = "2026-12-05T10:00:00Z") => ({
  id,
  workspace_id: WS,
  user_id: "u1",
  title,
  status: "active",
  created_at: updated,
  updated_at: updated,
});

const FLOOR: AgentFloorResponse = {
  session_id: SESSION_ID,
  runs: [
    {
      id: RUN_DEV,
      role: "developer",
      status: "completed",
      started_at: "2026-12-05T10:00:00Z",
      completed_at: "2026-12-05T10:01:00Z",
    },
  ],
  requests: [],
  verification: null,
  probes_count: 0,
};

const run = (id: string, overrides: Record<string, unknown> = {}) => ({
  id,
  workspace_id: WS,
  user_id: "u1",
  session_id: SESSION_ID,
  role: "developer",
  prompt: "Add a cache",
  status: "completed",
  provider: "mock",
  model: "m",
  tokens_used: 0,
  input_tokens: 0,
  output_tokens: 0,
  estimated_cost: 0,
  started_at: "2026-12-05T10:00:00Z",
  completed_at: "2026-12-05T10:01:00Z",
  error_message: null,
  events: [],
  ...overrides,
});

const SETUP_RUN = run(RUN_SETUP, {
  session_id: null,
  role: "devops",
  prompt: "",
  started_at: "2026-12-01T10:00:00Z",
  completed_at: "2026-12-01T10:05:00Z",
  events: [
    {
      id: "ev-1",
      agent_run_id: RUN_SETUP,
      event_type: "output_text",
      content: "Installed dependencies and proposed 3 commands.",
      metadata: {},
      tool_call_id: null,
      created_at: "2026-12-01T10:04:00Z",
    },
  ],
});

const PHASES = ["constitution", "specify", "clarify", "plan", "analyze", "tasks", "implement"];

function workflow(id: string, name: string, updated: string): SpecWorkflowResponse {
  return {
    id,
    workspace_id: WS,
    user_id: "u1",
    feature_name: name,
    feature_slug: "001-x",
    description: "",
    branch: "001-x",
    spec_dir: "specs/001-x",
    worktree_path: null,
    status: "awaiting_review",
    current_phase: "specify",
    created_at: updated,
    updated_at: updated,
    phases: PHASES.map((phase, index) => ({
      id: `${id}-p${index}`,
      workflow_id: id,
      phase: phase as SpecWorkflowResponse["current_phase"],
      status: phase === "specify" ? "awaiting_review" : phase === "constitution" ? "approved" : "pending",
      artifact_path: null,
      agent_run_id: null,
      reviewed_by: null,
      reviewed_at: null,
      review_notes: null,
      attempt: 1,
      created_at: updated,
      updated_at: updated,
    })),
  };
}

class MockWebSocket {
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: (() => void) | null = null;
  onopen: (() => void) | null = null;
  onclose: (() => void) | null = null;
  readyState = 1;
  constructor(public url: string) {}
  close() {
    this.readyState = 3;
  }
  send() {}
}

beforeAll(() => {
  // React Flow's jsdom shims (gotcha 49), as in FloorPanel.test.tsx.
  class ResizeObserver {
    constructor(private callback: ResizeObserverCallback) {}
    observe(target: Element) {
      this.callback([{ target } as ResizeObserverEntry], this as unknown as globalThis.ResizeObserver);
    }
    unobserve() {}
    disconnect() {}
  }
  class DOMMatrixReadOnly {
    m22 = 1;
  }
  Object.assign(globalThis, { ResizeObserver, DOMMatrixReadOnly });
  Object.defineProperties(HTMLElement.prototype, {
    offsetHeight: { configurable: true, get: () => 100 },
    offsetWidth: { configurable: true, get: () => 168 },
  });
});

function jsonResponse(payload: unknown, status = 200) {
  return Promise.resolve({ ok: true, status, json: async () => payload });
}

type Stub = {
  sessions?: unknown[];
  workflows?: SpecWorkflowResponse[];
  setupRuns?: unknown[];
  /** Recent developer runs (they map a run to its conversation). */
  recentRuns?: unknown[];
  /** The review queue's items (every workspace's). */
  queue?: unknown[];
  verificationRuns?: Record<string, unknown>[];
  /** A conversation's turns. */
  turns?: unknown[];
  /** The workspace's custom commands. */
  commands?: { enabled: boolean }[];
};

function stubApi({
  sessions = [],
  workflows = [],
  setupRuns = [],
  recentRuns = [],
  queue = [],
  verificationRuns = [],
  turns = [],
  commands = [],
}: Stub = {}) {
  const fetchMock = vi.fn((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (url.endsWith("/dashboard/review-queue")) return jsonResponse({ items: queue });
    if (url.endsWith("/commands")) return jsonResponse(commands);
    const verification = url.match(/\/verification\/runs\/([0-9a-f-]+)$/);
    if (verification) {
      const found = verificationRuns.find((item) => item.id === verification[1]);
      return jsonResponse(found ? { ...found, evidence: [] } : {});
    }
    if (url.includes("/verification/runs")) return jsonResponse(verificationRuns);
    if (url.endsWith(`/agent/sessions`) && method === "POST") {
      return jsonResponse(session(NEW_SESSION_ID, null, "2026-12-06T10:00:00Z"), 201);
    }
    if (url.includes("/turns") && method === "POST") {
      return jsonResponse(run("b1b2c3d4-0000-4000-8000-000000000009", { session_id: NEW_SESSION_ID }), 201);
    }
    if (url.endsWith("/spec/workflows") && method === "POST") {
      return jsonResponse(workflow(WF_2, "Export CSV", "2026-12-06T10:00:00Z"), 201);
    }
    if (method === "DELETE") return jsonResponse({ ok: true });
    if (url.includes("/agent/sessions?")) return jsonResponse(sessions);
    const detail = url.match(/\/agent\/sessions\/([0-9a-f-]+)$/);
    if (detail) return jsonResponse({ ...session(detail[1], "Add a cache"), turns });
    if (url.includes("/agent/floor")) return jsonResponse(FLOOR);
    if (url.includes("/agent/runs?") && url.includes("role=devops")) return jsonResponse(setupRuns);
    if (url.includes("/agent/runs?")) return jsonResponse(recentRuns);
    if (url.includes(`/agent/runs/${RUN_SETUP}`)) return jsonResponse(SETUP_RUN);
    if (url.includes(`/agent/runs/${RUN_DEV}`)) return jsonResponse(run(RUN_DEV));
    const flow = url.match(/\/spec\/workflows\/([0-9a-f-]+)$/);
    if (flow) return jsonResponse(workflows.find((item) => item.id === flow[1]) ?? {});
    if (url.endsWith("/spec/workflows")) return jsonResponse(workflows);
    if (url.includes("/artifact")) return jsonResponse({ phase: "specify", path: "spec.md", content: "# Spec" });
    if (url.includes("/agent/requests")) return jsonResponse([]);
    return jsonResponse({});
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function stubWidth(wide: boolean) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({
      matches: wide && query.includes("min-width: 1280px"),
      addEventListener: () => {},
      removeEventListener: () => {},
    })),
  );
}

function Location() {
  const location = useLocation();
  return <output data-testid="location">{location.search}</output>;
}

function renderPage(search = "", role: "owner" | "team_viewer" = "owner") {
  return render(
    <MemoryRouter initialEntries={[`/workspaces/${WS}${search}`]}>
      <WorkspaceRoleContext.Provider value={role}>
        <WorkspacePathContext.Provider value={`/workspaces/${WS}`}>
          <Routes>
            <Route
              path="/workspaces/:workspaceId"
              element={
                <>
                  <FloorHomeView workspace={workspace} onPreviewStatusChange={() => {}} />
                  <Location />
                </>
              }
            />
          </Routes>
        </WorkspacePathContext.Provider>
      </WorkspaceRoleContext.Provider>
    </MemoryRouter>,
  );
}

const search = () => new URLSearchParams(screen.getByTestId("location").textContent ?? "");
const detail = () => screen.getByRole("region", { name: "Detail" });

beforeEach(() => {
  stubWidth(true);
  vi.stubGlobal("WebSocket", MockWebSocket as unknown as typeof WebSocket);
  // The tour (E6) is tested on its own below; elsewhere it has been seen.
  window.localStorage.setItem("enigma.tour-seen", "1");
});

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("FloorHomeView", () => {
  it("shows the work, the Floor and the detail side by side, the newest work selected", async () => {
    stubApi({ sessions: [session(SESSION_ID, "Add a cache")] });

    renderPage();

    const page = await screen.findByTestId("floor-home");
    expect(page).toHaveAttribute("data-layout", "columns");
    expect(screen.getByRole("heading", { name: /^Work/ })).toBeInTheDocument();
    expect(await screen.findByRole("region", { name: "Floor" })).toBeInTheDocument();
    expect(screen.queryByRole("tablist", { name: "Workspace" })).toBeNull();
    // The newest work is selected and written down; its thread and composer are in the panel.
    await waitFor(() => expect(search().get("session")).toBe(SESSION_ID));
    expect(await within(detail()).findByText(/What should the agent work on/)).toBeInTheDocument();
    expect(within(detail()).getByTestId("agent-composer")).toBeInTheDocument();
  });

  it("makes the columns tabs under 1280 px, the work's activity first", async () => {
    stubWidth(false);
    stubApi({ sessions: [session(SESSION_ID, "Add a cache")] });

    renderPage();

    expect(await screen.findByTestId("floor-home")).toHaveAttribute("data-layout", "tabs");
    const tabs = within(screen.getByRole("tablist", { name: "Workspace" })).getAllByRole("tab");
    expect(tabs.map((tab) => tab.textContent)).toEqual(["Detail", "Work", "Floor"]);
    expect(tabs[0]).toHaveAttribute("aria-selected", "true");
  });

  it("selecting a station shows its run in the detail panel and puts it in the URL", async () => {
    stubWidth(false);
    stubApi({ sessions: [session(SESSION_ID, "Add a cache")] });
    renderPage(`?session=${SESSION_ID}&pane=floor`);

    fireEvent.click(await screen.findByLabelText(/^Developer:/));

    await waitFor(() => expect(search().get("run")).toBe(RUN_DEV));
    // On a narrow screen the detail tab comes forward.
    expect(search().get("pane")).toBe("detail");
    expect(await screen.findByRole("heading", { name: "Agent run" })).toBeInTheDocument();
    expect(screen.getByLabelText(/^Developer:/)).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(screen.getByRole("button", { name: "Back to the conversation" }));
    await waitFor(() => expect(search().get("run")).toBeNull());
    expect(search().get("session")).toBe(SESSION_ID);
  });

  it("the Floor is a side panel that can be closed to a rail, and the choice is remembered", async () => {
    stubApi({ sessions: [session(SESSION_ID, "Add a cache")] });
    renderPage(`?session=${SESSION_ID}`);

    expect(await screen.findByRole("region", { name: "Floor" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Hide floor" }));

    expect(screen.queryByRole("region", { name: "Floor" })).toBeNull();
    const show = screen.getByRole("button", { name: "Show floor" });
    expect(show).toHaveAttribute("aria-expanded", "false");
    expect(window.localStorage.getItem("enigma.floor-open")).toBe("0");
    // The conversation stays where it was.
    expect(within(detail()).getByTestId("agent-composer")).toBeInTheDocument();

    fireEvent.click(show);
    expect(await screen.findByRole("region", { name: "Floor" })).toBeInTheDocument();
    expect(window.localStorage.getItem("enigma.floor-open")).toBe("1");
  });

  it("opens with the Floor closed when it was closed last time", async () => {
    window.localStorage.setItem("enigma.floor-open", "0");
    stubApi({ sessions: [session(SESSION_ID, "Add a cache")] });
    renderPage(`?session=${SESSION_ID}`);

    expect(await screen.findByRole("button", { name: "Show floor" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Floor" })).toBeNull();
  });

  it("opens the conversation and run named in the URL", async () => {
    const fetchMock = stubApi({ sessions: [session(SESSION_ID, "Add a cache")] });

    renderPage(`?session=${SESSION_ID}&run=${RUN_DEV}`);

    expect(await screen.findByRole("heading", { name: "Agent run" })).toBeInTheDocument();
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([url]) => String(url).includes(`session_id=${SESSION_ID}`)),
      ).toBe(true),
    );
  });

  it("opens the conversation of a run a link names alone (the old agents?run= URL)", async () => {
    stubApi({ sessions: [session(SESSION_ID, "Add a cache")] });

    renderPage(`?run=${RUN_DEV}`);

    await waitFor(() => expect(search().get("session")).toBe(SESSION_ID));
    expect(search().get("run")).toBe(RUN_DEV);
    expect(await screen.findByRole("heading", { name: "Agent run" })).toBeInTheDocument();
  });

  it("offers the New work box when there is no work, and Quick starts a conversation", async () => {
    const fetchMock = stubApi();
    const user = userEvent.setup();

    renderPage();

    const floor = await screen.findByRole("region", { name: "Floor" });
    expect(await within(floor).findByText(/No work yet. The steps to get started are in the detail panel/)).toBeInTheDocument();
    // E6: setting up is step 1 of the empty state, in the detail panel.
    expect(await within(detail()).findByRole("button", { name: /Set up environment/ })).toBeInTheDocument();
    const box = await within(detail()).findByTestId("new-work-composer");
    await user.type(within(box).getByLabelText("What should the agent do?"), "Add a cache");
    await user.click(within(box).getByRole("button", { name: "Start" }));

    await waitFor(() => expect(search().get("session")).toBe(NEW_SESSION_ID));
    const turn = fetchMock.mock.calls.find(([url, init]) => String(url).includes("/turns") && init?.method === "POST");
    expect(turn?.[0]).toContain(`/agent/sessions/${NEW_SESSION_ID}/turns`);
    expect(JSON.parse(String(turn?.[1]?.body))).toMatchObject({ prompt: "Add a cache" });
    // The server titles a conversation from its first prompt; the thread's read updates the row.
    expect(
      await within(screen.getByRole("list", { name: "Work items" })).findByText("Add a cache"),
    ).toBeInTheDocument();
  });

  it("New work opens the box with the cursor in it", async () => {
    stubApi({ sessions: [session(SESSION_ID, "Add a cache")] });
    const user = userEvent.setup();
    renderPage();
    await waitFor(() => expect(search().get("session")).toBe(SESSION_ID));

    await user.click(screen.getByTestId("new-work"));

    await waitFor(() => expect(search().get("compose")).toBe("1"));
    expect(search().get("session")).toBeNull();
    await waitFor(() =>
      expect(document.activeElement).toBe(
        within(screen.getByTestId("new-work-composer")).getByRole("textbox"),
      ),
    );
  });

  it("Planned starts a Spec Kit workflow and selects it", async () => {
    const fetchMock = stubApi({ sessions: [session(SESSION_ID, "Add a cache")] });
    window.localStorage.setItem(`enigma.work-mode:${WS}`, "planned");
    const user = userEvent.setup();
    renderPage("?compose=1");

    const box = await within(detail()).findByTestId("new-work-composer");
    await user.type(within(box).getByLabelText("Feature name"), "Export CSV");
    await user.type(within(box).getByLabelText("Describe what you want built"), "Download as CSV");
    await user.click(within(box).getByRole("button", { name: "Start planned work" }));

    await waitFor(() => expect(search().get("workflow")).toBe(WF_2));
    const created = fetchMock.mock.calls.find(
      ([url, init]) => String(url).endsWith("/spec/workflows") && init?.method === "POST",
    );
    expect(JSON.parse(String(created?.[1]?.body))).toEqual({
      feature_name: "Export CSV",
      description: "Download as CSV",
    });
    expect(await screen.findByRole("navigation", { name: "Phases" })).toBeInTheDocument();
  });

  it("opens the workflow a review-queue link names: its phases above the Floor, the phase in the panel", async () => {
    stubApi({
      sessions: [session(SESSION_ID, "Add a cache")],
      workflows: [
        workflow(WF_1, "Add SSO login", "2026-12-05T11:00:00Z"),
        workflow(WF_2, "Export CSV", "2026-12-04T11:00:00Z"),
      ],
    });

    renderPage(`?workflow=${WF_2}`);

    expect(await within(detail()).findByRole("heading", { name: "Export CSV" })).toBeInTheDocument();
    const phases = screen.getByRole("navigation", { name: "Phases" });
    expect(within(phases).getByRole("button", { name: "Specify, waiting for review" })).toHaveAttribute(
      "aria-current",
      "step",
    );
    expect(screen.getByText("Roles join when implement starts.")).toBeInTheDocument();
    expect(await within(detail()).findByRole("heading", { name: "Specify" })).toBeInTheDocument();

    fireEvent.click(within(phases).getByRole("button", { name: "Plan, not run" }));
    await waitFor(() => expect(search().get("phase")).toBe("plan"));
    expect(await within(detail()).findByRole("heading", { name: "Plan" })).toBeInTheDocument();
  });

  it("lists setup runs, which have no conversation, and shows the selected one's progress", async () => {
    stubApi({ sessions: [session(SESSION_ID, "Fix parser")], setupRuns: [SETUP_RUN] });
    const user = userEvent.setup();
    renderPage(`?session=${SESSION_ID}`);

    await user.click(await screen.findByRole("button", { name: /Set up environment/ }));

    await waitFor(() => expect(search().get("run")).toBe(RUN_SETUP));
    expect(await screen.findByText("Installed dependencies and proposed 3 commands.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Setup run" })).toBeInTheDocument();
    expect(screen.getByLabelText(/^DevOps:/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Fix parser/ }));
    expect(await within(detail()).findByText(/What should the agent work on/)).toBeInTheDocument();
  });

  it("opens on the setup run a link names", async () => {
    const fetchMock = stubApi({ sessions: [session(SESSION_ID, "Fix parser")], setupRuns: [SETUP_RUN] });

    renderPage(`?run=${RUN_SETUP}`);

    expect(await screen.findByText("Installed dependencies and proposed 3 commands.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Setup run" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Set up environment/ })).toHaveAttribute("aria-current", "true");
    expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining(`/agent/runs/${RUN_SETUP}`), expect.anything());
  });

  it("deletes a conversation after confirmation", async () => {
    const fetchMock = stubApi({ sessions: [session(SESSION_ID, "Doomed")] });
    const user = userEvent.setup();
    renderPage(`?session=${SESSION_ID}`);

    await user.click(await screen.findByLabelText("Delete session"));
    await user.click(screen.getByRole("button", { name: "Delete" }));

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining(`/agent/sessions/${SESSION_ID}`),
        expect.objectContaining({ method: "DELETE" }),
      ),
    );
    await waitFor(() => expect(search().get("session")).toBeNull());
  });

  describe("gates and evidence (Plan 14 E5)", () => {
    const VR_QUICK = "d1b2c3d4-0000-4000-8000-000000000011";
    const VR_SETUP = "d1b2c3d4-0000-4000-8000-000000000012";
    const queued = (overrides: Record<string, unknown>) => ({
      type: "verification_run",
      id: VR_QUICK,
      workspace_id: WS,
      workspace_name: "Demo",
      title: "Add a cache",
      source: "agent_run",
      source_agent_run_id: RUN_DEV,
      spec_workflow_id: null,
      phase: null,
      updated_at: "2026-12-05T10:02:00Z",
      ...overrides,
    });
    const verification = (id: string, overrides: Record<string, unknown> = {}) => ({
      id,
      workspace_id: WS,
      plan_ref: "Add a cache",
      status: "review",
      source_agent_run_id: RUN_DEV,
      spec_workflow_id: null,
      kind: "change",
      setup_agent_run_id: null,
      created_at: "2026-12-05T10:02:00Z",
      updated_at: "2026-12-05T10:02:00Z",
      ...overrides,
    });
    const strip = () => screen.getByRole("region", { name: /Needs your review/ });

    it("shows no strip when nothing waits", async () => {
      stubApi({ sessions: [session(SESSION_ID, "Add a cache")] });
      renderPage();
      await screen.findByRole("button", { name: /Add a cache/ });
      expect(screen.queryByRole("region", { name: /Needs your review/ })).not.toBeInTheDocument();
    });

    it("a waiting verification marks its conversation and opens it on the Evidence tab", async () => {
      stubApi({
        sessions: [session(SESSION_ID, "Add a cache"), session(NEW_SESSION_ID, "Other", "2026-12-06T10:00:00Z")],
        recentRuns: [run(RUN_DEV)],
        queue: [queued({}), queued({ id: "other-ws", workspace_id: "elsewhere" })],
        verificationRuns: [verification(VR_QUICK)],
        turns: [run(RUN_DEV)],
      });
      const user = userEvent.setup();
      renderPage();

      const item = await screen.findByRole("button", { name: /Add a cache/ });
      await waitFor(() => expect(item).toHaveTextContent("Needs you"));
      await waitFor(() => expect(strip()).toHaveTextContent("1 waiting"));

      await user.click(within(strip()).getByRole("button", { name: /Verification · Add a cache/ }));

      await waitFor(() => expect(search().get("session")).toBe(SESSION_ID));
      expect(search().get("verification")).toBe(VR_QUICK);
      expect(search().get("detail")).toBe("evidence");
      expect(await screen.findByRole("tab", { name: "Evidence, 1 waiting" })).toHaveAttribute(
        "aria-selected",
        "true",
      );
      expect(await screen.findByRole("button", { name: "Approve" })).toBeInTheDocument();
    });

    it("finds the conversation of a verification link it has not loaded (the old verify?run= URL)", async () => {
      stubApi({
        sessions: [session(SESSION_ID, "Add a cache")],
        verificationRuns: [verification(VR_QUICK, { status: "approved" })],
        turns: [run(RUN_DEV)],
      });
      renderPage(`?verification=${VR_QUICK}&detail=evidence`);

      await waitFor(() => expect(search().get("session")).toBe(SESSION_ID));
      expect(search().get("verification")).toBe(VR_QUICK);
      expect(await screen.findByRole("tab", { name: "Evidence" })).toHaveAttribute("aria-selected", "true");
    });

    it("a setup proof opens its setup item, asking to approve the environment", async () => {
      stubApi({
        setupRuns: [SETUP_RUN],
        queue: [queued({ id: VR_SETUP, source: "setup", source_agent_run_id: null, title: "Setup proof" })],
        verificationRuns: [
          verification(VR_SETUP, { kind: "setup", source_agent_run_id: null, setup_agent_run_id: RUN_SETUP }),
        ],
      });
      const user = userEvent.setup();
      renderPage();

      await user.click(await within(await screen.findByRole("region", { name: /Needs your review/ })).findByRole("button", { name: /Setup proof/ }));

      await waitFor(() => expect(search().get("run")).toBe(RUN_SETUP));
      expect(search().get("verification")).toBe(VR_SETUP);
      expect(await screen.findByRole("button", { name: "Approve environment" })).toBeInTheDocument();
    });

    it.each([
      ["spec_phase", "plan", /Phase: plan/],
      ["spec_qa", null, /QA probes/],
    ] as const)("a %s gate opens its workflow on the Activity tab", async (type, phase, name) => {
      stubApi({
        workflows: [workflow(WF_1, "Export CSV", "2026-12-04T10:00:00Z")],
        queue: [
          queued({
            type,
            id: type === "spec_qa" ? WF_1 : "p-plan",
            source: "spec_workflow",
            source_agent_run_id: null,
            spec_workflow_id: WF_1,
            phase,
            title: "Export CSV",
          }),
        ],
      });
      const user = userEvent.setup();
      renderPage(`?compose=1`);

      await user.click(await within(await screen.findByRole("region", { name: /Needs your review/ })).findByRole("button", { name }));

      await waitFor(() => expect(search().get("workflow")).toBe(WF_1));
      expect(search().get("phase")).toBe(phase);
      expect(search().get("detail")).toBe("activity");
      expect(search().get("compose")).toBeNull();
    });

    it("tells a viewer, in one sentence, that verification is not theirs to see", async () => {
      const fetchMock = stubApi({ sessions: [session(SESSION_ID, "Add a cache")] });
      const user = userEvent.setup();
      renderPage(`?session=${SESSION_ID}`, "team_viewer");

      await user.click(await screen.findByRole("tab", { name: "Evidence" }));

      expect(await screen.findByText(/need permission to run agents/)).toBeInTheDocument();
      expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/verification/runs"))).toBe(false);
    });
  });

  describe("the empty state and the tour (Plan 14 E6)", () => {
    beforeEach(() => window.localStorage.removeItem("enigma.tour-seen"));

    it.each([
      [[], ["Start here", "To do", "Later"]],
      [[{ enabled: false }], ["Start here", "To do", "Later"]],
      [[{ enabled: true }], ["Done", "Start here", "Later"]],
    ] as const)("shows the three steps with their state (commands %j)", async (commands, states) => {
      window.localStorage.setItem("enigma.tour-seen", "1");
      stubApi({ commands: [...commands] });
      renderPage();

      await waitFor(() => expect(screen.getByTestId("step-1")).not.toHaveTextContent("Checking"));
      states.forEach((state, index) =>
        expect(screen.getByTestId(`step-${index + 1}`)).toHaveTextContent(state),
      );
      const setUp = within(screen.getByTestId("step-1")).queryByRole("button", { name: /Set up environment/ });
      expect(Boolean(setUp)).toBe(states[0] !== "Done");
    });

    it("Write it puts the cursor in the New work box", async () => {
      window.localStorage.setItem("enigma.tour-seen", "1");
      stubApi();
      const user = userEvent.setup();
      renderPage();

      await user.click(await screen.findByRole("button", { name: /Write it/ }));
      await waitFor(() => expect(screen.getByLabelText("What should the agent do?")).toHaveFocus());
    });

    it("shows no steps once there is work", async () => {
      stubApi({ sessions: [session(SESSION_ID, "Add a cache")] });
      renderPage();
      await screen.findByRole("button", { name: /Add a cache/ });
      expect(screen.queryByRole("heading", { name: "Get started" })).not.toBeInTheDocument();
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    it("walks the tour by keyboard, Back and Next, and returns focus when done", async () => {
      stubApi();
      const user = userEvent.setup();
      renderPage();

      const dialog = await screen.findByRole("dialog", { name: "Your work" });
      expect(dialog).toHaveTextContent("Step 1 of 5");
      expect(within(dialog).getByRole("heading", { name: "Your work" })).toHaveFocus();
      expect(within(dialog).queryByRole("button", { name: "Back" })).not.toBeInTheDocument();

      await user.click(within(dialog).getByRole("button", { name: "Next" }));
      expect(await screen.findByRole("dialog", { name: "New work, two modes" })).toHaveTextContent("Step 2 of 5");
      await user.click(screen.getByRole("button", { name: "Back" }));
      expect(screen.getByRole("dialog", { name: "Your work" })).toBeInTheDocument();

      for (const title of ["New work, two modes", "The Floor", "Activity, Evidence, Preview", "Needs your review"]) {
        await user.keyboard("{Tab}");
        await user.click(screen.getByRole("button", { name: "Next" }));
        expect(await screen.findByRole("dialog", { name: title })).toBeInTheDocument();
      }
      await user.click(screen.getByRole("button", { name: "Done" }));

      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      expect(window.localStorage.getItem("enigma.tour-seen")).toBe("1");
    });

    it("Escape skips the tour, which is then not shown again", async () => {
      stubApi();
      const user = userEvent.setup();
      const first = renderPage();

      await screen.findByRole("dialog", { name: "Your work" });
      await user.keyboard("{Escape}");
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      first.unmount();

      renderPage();
      await screen.findByRole("heading", { name: "Get started" });
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    it("the help button replays the tour, returns focus to it, and lists the glossary", async () => {
      window.localStorage.setItem("enigma.tour-seen", "1");
      stubApi({ sessions: [session(SESSION_ID, "Add a cache")] });
      const user = userEvent.setup();
      renderPage();

      const help = await screen.findByRole("button", { name: "Help: tour and glossary" });
      await user.click(help);
      expect(help).toHaveAttribute("aria-expanded", "true");
      const region = screen.getByRole("region", { name: "Help" });
      expect(within(region).getByText("Setup proof")).toBeInTheDocument();

      await user.click(within(region).getByRole("button", { name: "Take the tour" }));
      expect(await screen.findByRole("dialog", { name: "Your work" })).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Skip tour" }));
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      expect(help).toHaveFocus();
    });
  });
});
