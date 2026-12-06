import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { AgentFloorResponse, AgentRequestResponse } from "../../lib/api";
import { announceAgentRequestHint } from "../../lib/agentRequestHint";
import { buildFloor, type Station } from "./floorModel";
import { toFlow } from "./flowElements";
import { FloorPanel } from "./index";

class MockWebSocket {
  static OPEN = 1;
  static instances: MockWebSocket[] = [];
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: (() => void) | null = null;
  onopen: (() => void) | null = null;
  onclose: (() => void) | null = null;
  readyState = 1;
  constructor(public url: string) {
    MockWebSocket.instances.push(this);
  }
  close() {
    this.readyState = 3;
    this.onclose?.();
  }
  send() {}
  emit(payload: unknown) {
    this.onmessage?.({ data: JSON.stringify(payload) } as MessageEvent);
  }
}

// React Flow measures its nodes; jsdom measures nothing (the library's own testing guide).
beforeAll(() => {
  class ResizeObserver {
    constructor(private callback: ResizeObserverCallback) {}
    observe(target: Element) {
      this.callback([{ target } as ResizeObserverEntry], this as unknown as globalThis.ResizeObserver);
    }
    unobserve() {}
    disconnect() {}
  }
  class DOMMatrixReadOnly {
    m22: number;
    constructor(transform?: string) {
      const scale = transform?.match(/scale\(([0-9.]+)\)/)?.[1];
      this.m22 = scale ? Number(scale) : 1;
    }
  }
  // Assigned, not stubbed: `vi.unstubAllGlobals()` after each test must leave them in place.
  Object.assign(globalThis, { ResizeObserver, DOMMatrixReadOnly });
  Object.defineProperties(HTMLElement.prototype, {
    offsetHeight: { configurable: true, get: () => 100 },
    offsetWidth: { configurable: true, get: () => 168 },
  });
  (SVGElement.prototype as unknown as { getBBox: () => DOMRect }).getBBox = () =>
    ({ x: 0, y: 0, width: 40, height: 12 }) as DOMRect;
});

const REQUEST: AgentRequestResponse = {
  id: "req-1",
  workspace_id: "w1",
  session_id: "s1",
  from_run_id: "run-asker",
  from_role: "developer",
  to_role: "devops",
  need: "Redis on 127.0.0.1:6379 <b>for the cache</b>",
  status: "running",
  result: null,
  handler_run_id: "run-handler",
  answer_run_id: null,
  created_at: "2026-12-05T10:01:00Z",
  resolved_at: null,
  answered_at: null,
};

function floorWith(overrides: Partial<AgentFloorResponse> = {}): AgentFloorResponse {
  return {
    session_id: "s1",
    runs: [
      { id: "run-asker", role: "developer", status: "completed", started_at: "2026-12-05T10:00:00Z", completed_at: "2026-12-05T10:01:00Z" },
      { id: "run-handler", role: "devops", status: "executing", started_at: "2026-12-05T10:01:05Z", completed_at: null },
    ],
    requests: [REQUEST],
    verification: null,
    probes_count: 0,
    ...overrides,
  };
}

const SESSION = {
  id: "s1",
  workspace_id: "w1",
  user_id: "u1",
  title: "Add a session cache",
  status: "active",
  created_at: "2026-12-05T10:00:00Z",
  updated_at: "2026-12-05T10:00:00Z",
};

function jsonResponse(payload: unknown, ok = true, status = 200) {
  return { ok, status, json: async () => payload };
}

/** Stubs fetch; returns how many times the floor endpoint was read. */
function stubApi(floors: AgentFloorResponse[], sessions: unknown[] = [SESSION]) {
  let reads = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string) => {
      if (url.includes("/agent/floor")) {
        const floor = floors[Math.min(reads, floors.length - 1)];
        reads += 1;
        return Promise.resolve(jsonResponse(floor));
      }
      if (url.includes("/agent/sessions")) return Promise.resolve(jsonResponse(sessions));
      return Promise.resolve(jsonResponse({}));
    }),
  );
  return () => reads;
}

function stubReducedMotion(reduced: boolean) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({
      matches: reduced && query.includes("prefers-reduced-motion"),
      addEventListener: () => {},
      removeEventListener: () => {},
    })),
  );
}

/** Plan 14 E3: the Floor page picks the conversation and owns the selection. */
function renderFloor(
  sessionId: string | null = "s1",
  props: {
    selectedRunId?: string | null;
    selectedVerificationId?: string | null;
    onSelectStation?: (station: Station) => void;
    onOpenRun?: (runId: string) => void;
  } = {},
) {
  return render(
    <MemoryRouter initialEntries={["/workspaces/w1"]}>
      <Routes>
        <Route
          path="/workspaces/:workspaceId"
          element={
            <FloorPanel
              workspaceId="w1"
              sessionId={sessionId}
              selectedRunId={props.selectedRunId ?? null}
              selectedVerificationId={props.selectedVerificationId ?? null}
              onSelectStation={props.onSelectStation ?? (() => {})}
              onOpenRun={props.onOpenRun ?? (() => {})}
              emptyState={<p>No conversation yet.</p>}
            />
          }
        />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.stubGlobal("WebSocket", MockWebSocket as unknown as typeof WebSocket);
  stubReducedMotion(false);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  MockWebSocket.instances = [];
});

describe("FloorPanel", () => {

  it("draws a station per role, each a button that selects its run, with its state as text", async () => {
    stubApi([floorWith()]);
    const onSelectStation = vi.fn();

    renderFloor("s1", { selectedRunId: "run-asker", onSelectStation });

    // jsdom measures nothing, so React Flow keeps its nodes `visibility: hidden` and they have
    // no accessible name there: the stations are found by their label.
    const devops = await screen.findByLabelText(/^DevOps: Working/);
    expect(devops.tagName).toBe("BUTTON");
    expect(devops).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByLabelText("Developer: Waiting. Waiting for devops")).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    fireEvent.click(devops);
    expect(onSelectStation).toHaveBeenCalledWith(
      expect.objectContaining({ id: "devops", runId: "run-handler" }),
    );
    // A role that has not run has nothing to show: it explains itself but selects nothing.
    const qa = screen.getByLabelText(/^QA: Idle/);
    expect(qa).toHaveAttribute("aria-disabled", "true");
    expect(qa).not.toHaveAttribute("aria-pressed");
    fireEvent.click(qa);
    expect(onSelectStation).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Routing to devops")).toBeInTheDocument();
  });

  it("explains each station from the glossary", async () => {
    stubApi([floorWith()]);
    renderFloor();

    expect(await screen.findByLabelText(/^Orchestrator:/)).toHaveAccessibleDescription(
      /not a model/,
    );
    expect(screen.getByLabelText(/^DevOps:/)).toHaveAccessibleDescription(/Sets up what the code/);
  });

  it("opens a request's text, as text, and shows its runs in the detail panel", async () => {
    stubApi([floorWith()]);
    const onOpenRun = vi.fn();
    renderFloor("s1", { onOpenRun });

    fireEvent.click(await screen.findByRole("button", { name: /developer asked devops/ }));

    // An agent wrote it: the markup in it is shown, not rendered.
    expect(screen.getAllByText(REQUEST.need).length).toBeGreaterThan(0);
    expect(document.querySelector("b")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show the devops run" }));
    expect(onOpenRun).toHaveBeenCalledWith("run-handler");
  });

  it("shows the active run's last tool call from its stream, and reads the floor when it ends", async () => {
    const done = floorWith({
      runs: [floorWith().runs[0], { ...floorWith().runs[1], status: "completed" }],
    });
    const reads = stubApi([floorWith(), done]);
    renderFloor();

    await waitFor(() => expect(MockWebSocket.instances).toHaveLength(1));
    const socket = MockWebSocket.instances[0];
    expect(socket.url).toContain("/agent/runs/run-handler/stream");
    act(() => {
      socket.onopen?.();
      socket.emit({ id: "e1", event_type: "tool_call", content: "run", metadata: { tool: "run_command" } });
    });
    expect(await screen.findByText("Last tool: run_command")).toBeInTheDocument();

    act(() => socket.emit({ id: "e2", event_type: "status", content: "completed", metadata: {} }));

    await waitFor(() => expect(reads()).toBe(2));
    expect(await screen.findByText("Last run: completed")).toBeInTheDocument();
  });

  it("reads the floor again on a request hint (and so on a stream reconnect)", async () => {
    const reads = stubApi([floorWith({ runs: [], requests: [] }), floorWith()]);
    renderFloor();
    await screen.findByText("No role has asked another for anything yet.");

    act(() => announceAgentRequestHint());

    expect(await screen.findByRole("button", { name: /developer asked devops/ })).toBeInTheDocument();
    expect(reads()).toBe(2);
  });

  it("polls as a fallback while something is moving", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const reads = stubApi([floorWith()]);
    renderFloor();
    await screen.findByLabelText(/^DevOps: Working/);

    await act(() => vi.advanceTimersByTimeAsync(10_000));

    await waitFor(() => expect(reads()).toBe(2));
  });

  it("opens the conversation named in the link", async () => {
    const reads = stubApi([floorWith({ session_id: "s9" })]);

    renderFloor("s9");

    await waitFor(() => expect(reads()).toBe(1));
    const [url] = vi.mocked(fetch).mock.calls.find(([called]) => String(called).includes("/agent/floor"))!;
    expect(String(url)).toContain("session_id=s9");
  });

  it("shows the page's empty state when the workspace has no conversation", async () => {
    const reads = stubApi([floorWith()], []);

    renderFloor(null);

    expect(await screen.findByText("No conversation yet.")).toBeInTheDocument();
    expect(reads()).toBe(0);
  });

  it("announces what changed, politely and not on open", async () => {
    const quiet = floorWith({ runs: [floorWith().runs[0]], requests: [] });
    stubApi([quiet, floorWith()]);
    renderFloor();
    await screen.findByText("No role has asked another for anything yet.");
    const live = screen.getByTestId("floor-announcement");
    expect(live).toHaveAttribute("aria-live", "polite");
    expect(live).toHaveTextContent("");

    act(() => announceAgentRequestHint());

    await waitFor(() =>
      expect(live).toHaveTextContent(
        "Orchestrator is working. Developer: waiting for devops. DevOps is working.",
      ),
    );
  });

  it("keeps the newest read when an older one answers late", async () => {
    const stale = floorWith({ runs: [], requests: [] });
    let release: (value: unknown) => void = () => {};
    let reads = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.includes("/agent/sessions")) return Promise.resolve(jsonResponse([SESSION]));
        if (!url.includes("/agent/floor")) return Promise.resolve(jsonResponse({}));
        reads += 1;
        // The first read hangs; the second (the hint's) answers at once.
        if (reads === 1) return new Promise((resolve) => (release = resolve));
        return Promise.resolve(jsonResponse(floorWith()));
      }),
    );
    renderFloor();
    await waitFor(() => expect(reads).toBe(1));

    act(() => announceAgentRequestHint());
    await screen.findByRole("button", { name: /developer asked devops/ });
    await act(async () => release(jsonResponse(stale)));

    expect(screen.getByRole("button", { name: /developer asked devops/ })).toBeInTheDocument();
  });

  it("stops retrying a conversation that does not exist", async () => {
    let reads = 0;
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.includes("/agent/sessions")) return Promise.resolve(jsonResponse([SESSION]));
        reads += 1;
        return Promise.resolve(jsonResponse({ detail: "Session not found" }, false, 404));
      }),
    );

    renderFloor();

    expect(await screen.findByRole("alert")).toHaveTextContent("no longer exists");
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(reads).toBe(1);
  });

  it("says so when the floor cannot be loaded", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) =>
        Promise.resolve(
          url.includes("/agent/sessions")
            ? jsonResponse([SESSION])
            : jsonResponse({ detail: "Service unavailable" }, false, 503),
        ),
      ),
    );

    renderFloor();

    expect(await screen.findByRole("alert")).toHaveTextContent("could not be loaded");
  });
});

describe("the travelling dot and reduced motion", () => {
  const model = buildFloor(floorWith(), null);

  it("moves along an active line", () => {
    const { edges } = toFlow(model, { narrow: false, reducedMotion: false });

    expect(edges.map((edge) => [edge.id, edge.data?.moving])).toEqual([
      ["req-1:ask", false],
      ["req-1:route", true],
    ]);
  });

  it("never moves with prefers-reduced-motion; the active line is still marked", () => {
    const { edges } = toFlow(model, { narrow: false, reducedMotion: true });

    expect(edges.every((edge) => edge.data?.moving === false)).toBe(true);
    expect(edges[1].data?.active).toBe(true);
  });

  it("draws no animation in the canvas when the person asked for none", async () => {
    stubApi([floorWith()]);
    stubReducedMotion(true);

    const { container } = renderFloor();
    await screen.findByLabelText(/^DevOps: Working/);

    expect(container.querySelector("animateMotion")).toBeNull();
  });

  it("lays the roles around the orchestrator on a narrow screen and cuts the label", () => {
    const { nodes, edges } = toFlow(model, { narrow: true, reducedMotion: false });

    const y = Object.fromEntries(nodes.map((node) => [node.id, node.position.y]));
    expect(y.developer).toBeLessThan(y.orchestrator);
    expect(y.qa).toBeGreaterThan(y.orchestrator);
    // The developer sits above: its lines use the orchestrator's top handles.
    expect(edges[0].targetHandle).toBe("in-top");
    expect(edges[0].data?.label.length).toBeLessThanOrEqual(23);
  });
});
