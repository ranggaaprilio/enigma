import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ReviewQueue } from "./ReviewQueue";

function jsonResponse(payload: unknown, ok = true, status = 200) {
  return { ok, status, headers: new Headers(), json: async () => payload };
}

function stubQueue(payload: unknown, ok = true, status = 200) {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => Promise.resolve(jsonResponse(payload, ok, status))),
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

const items = [
  {
    type: "verification_run",
    id: "11111111-1111-4111-8111-111111111111",
    workspace_id: "ws-1",
    workspace_name: "Shop",
    title: "Checkout totals add up",
    source: "agent_run",
    source_agent_run_id: "run-1",
    spec_workflow_id: null,
    phase: null,
    updated_at: "2026-12-01T10:00:00Z",
  },
  {
    type: "spec_phase",
    id: "phase-1",
    workspace_id: "ws-2",
    workspace_name: "Billing",
    title: "Export CSV",
    source: null,
    source_agent_run_id: null,
    spec_workflow_id: "wf-1",
    phase: "plan",
    updated_at: "2026-12-01T09:00:00Z",
  },
];

describe("ReviewQueue", () => {
  it("links each waiting gate straight to where it is decided", async () => {
    stubQueue({ items });
    render(
      <MemoryRouter>
        <ReviewQueue />
      </MemoryRouter>,
    );

    const run = await screen.findByRole("link", { name: /Checkout totals add up/ });
    expect(run).toHaveAttribute(
      "href",
      "/workspaces/ws-1?verification=11111111-1111-4111-8111-111111111111&detail=evidence",
    );
    expect(run).toHaveTextContent("Verification");
    expect(run).toHaveTextContent("Shop");
    const phase = screen.getByRole("link", { name: /Export CSV/ });
    expect(phase).toHaveAttribute("href", "/workspaces/ws-2?workflow=wf-1&phase=plan");
    expect(phase).toHaveTextContent("Spec Kit · plan");
    expect(screen.getByText("2 waiting")).toBeInTheDocument();
  });

  it("links proposed QA probes to their workflow on the Floor page", async () => {
    stubQueue({
      items: [{ ...items[1], type: "spec_qa", id: "wf-1", phase: null, title: "Add login" }],
    });
    render(
      <MemoryRouter>
        <ReviewQueue />
      </MemoryRouter>,
    );

    const gate = await screen.findByRole("link", { name: /Add login/ });
    expect(gate).toHaveAttribute("href", "/workspaces/ws-2?workflow=wf-1");
    expect(gate).toHaveTextContent("Spec Kit · QA probes");
  });

  it("labels a setup proof", async () => {
    stubQueue({ items: [{ ...items[0], source: "setup", title: "Setup: Prepare" }] });
    render(
      <MemoryRouter>
        <ReviewQueue />
      </MemoryRouter>,
    );

    expect(await screen.findByRole("link", { name: /Setup: Prepare/ })).toHaveTextContent(
      "Verification of a setup run",
    );
  });

  it("says so when nothing is waiting", async () => {
    stubQueue({ items: [] });
    render(
      <MemoryRouter>
        <ReviewQueue />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Nothing is waiting for your decision.")).toBeInTheDocument();
  });

  it("shows an error instead of an empty queue when it cannot load", async () => {
    stubQueue({ detail: "Database unavailable" }, false, 503);
    render(
      <MemoryRouter>
        <ReviewQueue />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Database unavailable")).toBeInTheDocument();
    expect(screen.queryByText("Nothing is waiting for your decision.")).not.toBeInTheDocument();
  });
});
