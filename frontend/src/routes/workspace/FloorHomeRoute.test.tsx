import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { WorkspaceRoleContext } from "../../auth/context";
import type { AgentFloorResponse, WorkspaceResponse } from "../../lib/api";
import { WorkspacePathContext } from "../../lib/workspacePath";
import { FloorHomeView } from "./FloorHomeRoute";

const WS = "3e15be87-2551-4d70-b972-33fdf68c49eb";
const SESSION_ID = "a1b2c3d4-0000-4000-8000-000000000001";
const NEW_SESSION_ID = "a1b2c3d4-0000-4000-8000-000000000002";
const RUN_DEV = "b1b2c3d4-0000-4000-8000-000000000003";

const workspace = {
  id: WS,
  name: "Demo",
  slug: "demo",
  status: "ready",
  viewer_role: "owner",
} as unknown as WorkspaceResponse;

const session = (id: string, title: string) => ({
  id,
  workspace_id: WS,
  user_id: "u1",
  title,
  status: "active",
  created_at: "2026-12-05T10:00:00Z",
  updated_at: "2026-12-05T10:00:00Z",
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

const RUN = {
  id: RUN_DEV,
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
};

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

function jsonResponse(payload: unknown) {
  return Promise.resolve({ ok: true, status: 200, json: async () => payload });
}

function stubApi(sessions: unknown[]) {
  const fetchMock = vi.fn((url: string, init?: RequestInit) => {
    if (url.endsWith(`/workspaces/${WS}/agent/sessions`) && init?.method === "POST") {
      return jsonResponse(session(NEW_SESSION_ID, "New one"));
    }
    if (url.includes("/agent/sessions?")) return jsonResponse(sessions);
    const detail = url.match(/\/agent\/sessions\/([0-9a-f-]+)$/);
    if (detail) return jsonResponse({ ...session(detail[1], "Add a cache"), turns: [] });
    if (url.includes("/agent/floor")) return jsonResponse(FLOOR);
    if (url.includes(`/agent/runs/${RUN_DEV}`)) return jsonResponse(RUN);
    if (url.includes("/verification/runs")) return jsonResponse([]);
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

function renderPage(search = "") {
  return render(
    <MemoryRouter initialEntries={[`/workspaces/${WS}${search}`]}>
      <WorkspaceRoleContext.Provider value="owner">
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

beforeEach(() => {
  stubWidth(true);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("FloorHomeView", () => {
  it("shows the work, the Floor and the detail side by side on a wide screen", async () => {
    stubApi([session(SESSION_ID, "Add a cache")]);

    renderPage();

    const page = await screen.findByTestId("floor-home");
    expect(page).toHaveAttribute("data-layout", "columns");
    expect(screen.getByRole("heading", { name: /^Work/ })).toBeInTheDocument();
    expect(await screen.findByRole("region", { name: "Floor" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Detail" })).toBeInTheDocument();
    expect(screen.queryByRole("tablist", { name: "Workspace" })).toBeNull();
    // Nothing selected: the detail panel shows the conversation, with its composer.
    expect(await screen.findByTestId("agent-composer")).toBeInTheDocument();
  });

  it("makes the columns tabs under 1280 px, the Floor first", async () => {
    stubWidth(false);
    stubApi([session(SESSION_ID, "Add a cache")]);

    renderPage();

    expect(await screen.findByTestId("floor-home")).toHaveAttribute("data-layout", "tabs");
    const tabs = within(screen.getByRole("tablist", { name: "Workspace" })).getAllByRole("tab");
    expect(tabs.map((tab) => tab.textContent)).toEqual(["Floor", "Work", "Detail"]);
    expect(tabs[0]).toHaveAttribute("aria-selected", "true");
  });

  it("selecting a station shows its run in the detail panel and puts it in the URL", async () => {
    stubWidth(false);
    stubApi([session(SESSION_ID, "Add a cache")]);
    renderPage();

    fireEvent.click(await screen.findByLabelText(/^Developer:/));

    await waitFor(() => expect(search().get("run")).toBe(RUN_DEV));
    // On a narrow screen the detail tab comes forward.
    expect(search().get("pane")).toBe("detail");
    expect(await screen.findByRole("heading", { name: "Agent run" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open full page" })).toHaveAttribute(
      "href",
      `/workspaces/${WS}/agents?run=${RUN_DEV}`,
    );
    expect(screen.getByLabelText(/^Developer:/)).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(screen.getByRole("button", { name: "Back to the conversation" }));
    await waitFor(() => expect(search().get("run")).toBeNull());
  });

  it("opens the conversation and run named in the URL", async () => {
    const fetchMock = stubApi([session(SESSION_ID, "Add a cache")]);

    renderPage(`?session=${SESSION_ID}&run=${RUN_DEV}`);

    expect(await screen.findByRole("heading", { name: "Agent run" })).toBeInTheDocument();
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([url]) => String(url).includes(`session_id=${SESSION_ID}`)),
      ).toBe(true),
    );
  });

  it("guides a workspace with no conversation, and New focuses the composer", async () => {
    stubApi([]);

    renderPage();

    expect(await screen.findByText(/No conversation yet/)).toBeInTheDocument();
    // The detail panel's button; the Work list has its own "New session" too.
    fireEvent.click(within(screen.getByRole("region", { name: "Detail" })).getByRole("button", { name: "New session" }));

    await waitFor(() => expect(search().get("session")).toBe(NEW_SESSION_ID));
    await waitFor(() =>
      expect(document.activeElement).toBe(
        within(screen.getByTestId("agent-composer")).getByRole("textbox"),
      ),
    );
  });
});
