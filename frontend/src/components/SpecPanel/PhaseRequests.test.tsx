import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { listAgentRequests, type AgentRequestResponse } from "../../lib/api";
import { PhaseRequests, formatPhaseTotals } from "./PhaseRequests";

vi.mock("../../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../lib/api")>();
  return { ...actual, listAgentRequests: vi.fn() };
});

function request(overrides: Partial<AgentRequestResponse> = {}): AgentRequestResponse {
  return {
    id: "11111111-1111-4111-8111-111111111111",
    workspace_id: "ws-1",
    session_id: "22222222-2222-4222-8222-222222222222",
    from_run_id: "run-1",
    from_role: "developer",
    to_role: "devops",
    need: "Redis on 6379",
    status: "fulfilled",
    result: "redis listened on 6379",
    handler_run_id: "33333333-3333-4333-8333-333333333333",
    answer_run_id: "run-2",
    created_at: "2026-12-06T00:00:00Z",
    resolved_at: "2026-12-06T00:01:00Z",
    answered_at: "2026-12-06T00:01:00Z",
    ...overrides,
  };
}

function inRoute(ui: React.ReactNode) {
  return (
    <MemoryRouter initialEntries={["/workspaces/ws-1/spec"]}>
      <Routes>
        <Route path="/workspaces/:id/spec" element={ui} />
      </Routes>
    </MemoryRouter>
  );
}

const SESSION = "22222222-2222-4222-8222-222222222222";

afterEach(() => {
  vi.clearAllMocks();
});

describe("PhaseRequests", () => {
  it("lists the conversation's requests as text and links each handler run", async () => {
    vi.mocked(listAgentRequests).mockResolvedValue([
      request({ need: "Redis‮ on 6379", result: "<b>up</b>" }),
    ]);

    render(inRoute(<PhaseRequests workspaceId="ws-1" sessionId={SESSION} />));

    expect(await screen.findByText("devops")).toBeInTheDocument();
    expect(screen.getByText("fulfilled")).toBeInTheDocument();
    // Agent text: control characters removed, never rendered as markup.
    expect(screen.getByText("Redis on 6379")).toBeInTheDocument();
    expect(screen.getByText("<b>up</b>")).toBeInTheDocument();
    // Plan 14 E4: the phase sits beside its floor; a handler run opens on the Floor page.
    expect(screen.queryByRole("link", { name: /floor/i })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open its run" })).toHaveAttribute(
      "href",
      "/workspaces/ws-1?run=33333333-3333-4333-8333-333333333333",
    );
    expect(listAgentRequests).toHaveBeenCalledWith("ws-1", SESSION, expect.anything());
  });

  it("renders nothing when the conversation asked nothing", async () => {
    vi.mocked(listAgentRequests).mockResolvedValue([]);

    const { container } = render(inRoute(<PhaseRequests workspaceId="ws-1" sessionId={SESSION} />));

    await waitFor(() => expect(listAgentRequests).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it("refetches when the phase moves to another run", async () => {
    vi.mocked(listAgentRequests).mockResolvedValue([request()]);

    const { rerender } = render(
      inRoute(<PhaseRequests workspaceId="ws-1" sessionId={SESSION} refreshKey="run-1" />),
    );
    await screen.findByText("devops");
    rerender(inRoute(<PhaseRequests workspaceId="ws-1" sessionId={SESSION} refreshKey="run-2" />));

    await waitFor(() => expect(listAgentRequests).toHaveBeenCalledTimes(2));
  });
});

describe("formatPhaseTotals", () => {
  it("shows tokens and cost when known", () => {
    expect(formatPhaseTotals(12345, 0.0234)).toBe("12,345 tokens · $0.0234");
    expect(formatPhaseTotals(200, null)).toBe("200 tokens");
    expect(formatPhaseTotals(null, null)).toBeNull();
    expect(formatPhaseTotals(undefined, undefined)).toBeNull();
  });
});
