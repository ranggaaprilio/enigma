import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AgentSessionResponse } from "../../lib/api";
import { AgentTab } from "./index";

// SessionThread opens a WebSocket only when a turn is active; stub it so nothing real happens.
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

const WS = "3e15be87-2551-4d70-b972-33fdf68c49eb";

function jsonResponse(payload: unknown, ok = true, status = 200) {
  return { ok, status, json: async () => payload };
}

function makeSession(overrides: Partial<AgentSessionResponse> = {}): AgentSessionResponse {
  return {
    id: "sess-1",
    workspace_id: WS,
    user_id: "user-1",
    title: "Existing session",
    status: "active",
    created_at: "2026-06-12T10:00:00Z",
    updated_at: "2026-06-12T10:00:00Z",
    ...overrides,
  };
}

function emptyDetail(session: AgentSessionResponse) {
  return { ...session, turns: [] };
}

afterEach(() => vi.restoreAllMocks());

function stubWebSocket() {
  vi.stubGlobal("WebSocket", MockWebSocket as unknown as typeof WebSocket);
}

describe("AgentTab (session-centric)", () => {
  it("lists sessions, auto-selects the first, and loads its thread", async () => {
    stubWebSocket();
    const session = makeSession({ id: "sess-1", title: "Fix parser" });
    const fetchMock = vi.fn((url: string) => {
      if (url.includes(`/agent/sessions/sess-1`)) return Promise.resolve(jsonResponse(emptyDetail(session)));
      if (url.includes(`/agent/sessions`)) return Promise.resolve(jsonResponse([session]));
      if (url.includes(`/agent/runs`)) return Promise.resolve(jsonResponse([]));
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<AgentTab workspaceId={WS} />);

    // The title appears in both the sidebar list and the thread header; the empty-hero loads
    // for the auto-selected session.
    expect((await screen.findAllByText("Fix parser")).length).toBeGreaterThanOrEqual(1);
    expect(await screen.findByText(/What should the agent work on/i)).toBeInTheDocument();
  });

  it("shows an empty state and creates a new session", async () => {
    stubWebSocket();
    const created = makeSession({ id: "sess-new", title: null });
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith(`/agent/sessions`) && init?.method === "POST")
        return Promise.resolve(jsonResponse(created, true, 201));
      if (url.includes(`/agent/sessions/sess-new`)) return Promise.resolve(jsonResponse(emptyDetail(created)));
      if (url.includes(`/agent/sessions`)) return Promise.resolve(jsonResponse([]));
      if (url.includes(`/agent/runs`)) return Promise.resolve(jsonResponse([]));
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<AgentTab workspaceId={WS} />);

    expect(await screen.findByText(/No sessions yet/i)).toBeInTheDocument();

    await userEvent.click(screen.getByTestId("new-session"));

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining(`/agent/sessions`),
        expect.objectContaining({ method: "POST" }),
      ),
    );
    // The new (untitled) session becomes selected and its empty thread loads.
    expect(await screen.findByText(/What should the agent work on/i)).toBeInTheDocument();
    expect(screen.getAllByText("Untitled session").length).toBeGreaterThanOrEqual(1);
  });

  describe("setup runs (Plan 11 B7)", () => {
    const RUN_ID = "33333333-3333-4333-8333-333333333333";
    const setupRun = {
      id: RUN_ID,
      workspace_id: WS,
      user_id: "user-1",
      session_id: null,
      role: "devops",
      prompt: "",
      status: "completed",
      provider: "openhands",
      model: "gpt-test",
      tokens_used: 10,
      input_tokens: 6,
      output_tokens: 4,
      estimated_cost: null,
      started_at: "2026-12-04T10:00:00Z",
      completed_at: "2026-12-04T10:05:00Z",
      error_message: null,
    };
    const setupRunDetail = {
      ...setupRun,
      events: [
        {
          id: "ev-1",
          agent_run_id: RUN_ID,
          event_type: "output_text",
          content: "Installed dependencies and proposed 3 commands.",
          metadata: {},
          tool_call_id: null,
          created_at: "2026-12-04T10:04:00Z",
        },
      ],
    };

    function stubSetupFetch() {
      const session = makeSession({ id: "sess-1", title: "Fix parser" });
      const fetchMock = vi.fn((url: string) => {
        if (url.includes(`/agent/runs/${RUN_ID}`)) return Promise.resolve(jsonResponse(setupRunDetail));
        if (url.includes(`/agent/runs`) && url.includes("role=devops"))
          return Promise.resolve(jsonResponse([setupRun]));
        if (url.includes(`/agent/sessions/sess-1`))
          return Promise.resolve(jsonResponse(emptyDetail(session)));
        if (url.includes(`/agent/sessions`)) return Promise.resolve(jsonResponse([session]));
        return Promise.resolve(jsonResponse([]));
      });
      vi.stubGlobal("fetch", fetchMock);
      return fetchMock;
    }

    it("lists setup runs, which have no session, and shows the selected one's progress", async () => {
      stubWebSocket();
      stubSetupFetch();

      render(<AgentTab workspaceId={WS} />);

      expect(await screen.findByText("Setup runs")).toBeInTheDocument();
      await userEvent.click(await screen.findByRole("button", { name: /Setup run/ }));

      expect(
        await screen.findByText("Installed dependencies and proposed 3 commands."),
      ).toBeInTheDocument();
      // The session thread gave way to the run.
      expect(screen.queryByText(/What should the agent work on/i)).not.toBeInTheDocument();

      await userEvent.click(screen.getAllByText("Fix parser")[0]);
      expect(await screen.findByText(/What should the agent work on/i)).toBeInTheDocument();
    });

    it("opens on the run a link names", async () => {
      stubWebSocket();
      const fetchMock = stubSetupFetch();

      render(<AgentTab workspaceId={WS} initialRunId={RUN_ID} />);

      expect(
        await screen.findByText("Installed dependencies and proposed 3 commands."),
      ).toBeInTheDocument();
      expect(screen.getByRole("heading", { name: "Setup run" })).toBeInTheDocument();
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining(`/agent/runs/${RUN_ID}`),
        expect.anything(),
      );
    });
  });

  it("renders the no-workspace empty state", () => {
    render(<AgentTab workspaceId={null} />);
    expect(screen.getByText("No workspace selected")).toBeInTheDocument();
  });

  it("deletes a session after confirmation", async () => {
    stubWebSocket();
    const session = makeSession({ id: "sess-1", title: "Doomed" });
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.includes(`/agent/sessions/sess-1`) && init?.method === "DELETE")
        return Promise.resolve(jsonResponse({ ok: true }));
      if (url.includes(`/agent/sessions/sess-1`)) return Promise.resolve(jsonResponse(emptyDetail(session)));
      if (url.includes(`/agent/sessions`)) return Promise.resolve(jsonResponse([session]));
      if (url.includes(`/agent/runs`)) return Promise.resolve(jsonResponse([]));
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<AgentTab workspaceId={WS} />);

    await userEvent.click(await screen.findByLabelText("Delete session"));
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining(`/agent/sessions/sess-1`),
        expect.objectContaining({ method: "DELETE" }),
      ),
    );
  });
});
