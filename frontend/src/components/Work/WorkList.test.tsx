import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { AgentRunResponse, AgentSessionResponse, SpecWorkflowResponse } from "../../lib/api";
import { buildWorkItems, type WorkItem } from "../../lib/workItems";
import { WorkList } from "./WorkList";

function session(overrides: Partial<AgentSessionResponse> = {}): AgentSessionResponse {
  return {
    id: "s1",
    workspace_id: "ws-1",
    user_id: "user-1",
    title: "Fix the parser",
    status: "active",
    created_at: "2026-06-12T10:00:00Z",
    updated_at: "2026-06-12T10:00:00Z",
    ...overrides,
  };
}

const workflow = {
  id: "wf-1",
  workspace_id: "ws-1",
  user_id: "user-1",
  feature_name: "Export CSV",
  feature_slug: "001-export-csv",
  description: "",
  branch: "001-export-csv",
  spec_dir: "specs/001-export-csv",
  worktree_path: null,
  status: "awaiting_review",
  current_phase: "plan",
  created_at: "2026-06-12T09:00:00Z",
  updated_at: "2026-06-12T11:00:00Z",
  phases: [],
} as SpecWorkflowResponse;

const setupRun = {
  id: "run-setup",
  workspace_id: "ws-1",
  user_id: "user-1",
  session_id: null,
  role: "devops",
  prompt: "",
  status: "executing",
  provider: "openhands",
  model: "m",
  tokens_used: 0,
  input_tokens: 0,
  output_tokens: 0,
  estimated_cost: null,
  started_at: "2026-06-12T08:00:00Z",
  completed_at: null,
  error_message: null,
} as AgentRunResponse;

function items(sessions: AgentSessionResponse[] = [session()], extra = true): WorkItem[] {
  return buildWorkItems({
    sessions,
    workflows: extra ? [workflow] : [],
    setupRuns: extra ? [setupRun] : [],
    recentRuns: [],
  });
}

function props(overrides: Partial<Parameters<typeof WorkList>[0]> = {}) {
  return {
    items: items(),
    selectedId: null,
    loading: false,
    error: null,
    hasMore: false,
    onSelect: vi.fn(),
    onNew: vi.fn(),
    onLoadMore: vi.fn(),
    onRename: vi.fn(),
    onDelete: vi.fn(),
    ...overrides,
  };
}

describe("WorkList", () => {
  it("shows an empty state when there is no work", () => {
    render(<WorkList {...props({ items: [] })} />);
    expect(screen.getByText(/No work yet/)).toBeInTheDocument();
  });

  it("lists every kind of work with its kind and status as text, newest first", () => {
    render(<WorkList {...props()} />);

    const rows = within(screen.getByRole("list", { name: "Work items" })).getAllByRole("listitem");
    expect(rows.map((row) => row.textContent)).toEqual([
      expect.stringMatching(/^Export CSVPlanned·Needs you/),
      expect.stringMatching(/^Fix the parserQuick·Idle/),
      expect.stringMatching(/^Set up environmentSetup·Working/),
    ]);
  });

  it("fires onNew and onSelect, and marks the selected item", async () => {
    const p = props({ selectedId: "s1" });
    render(<WorkList {...p} />);

    await userEvent.click(screen.getByTestId("new-work"));
    expect(p.onNew).toHaveBeenCalledTimes(1);

    await userEvent.click(screen.getByText("Export CSV"));
    expect(p.onSelect).toHaveBeenCalledWith(expect.objectContaining({ kind: "planned", id: "wf-1" }));
    expect(screen.getByRole("button", { name: /Fix the parser/ })).toHaveAttribute("aria-current", "true");
  });

  it("filters to what needs you and to what is active", async () => {
    render(<WorkList {...props()} />);

    await userEvent.click(screen.getByRole("button", { name: "Needs you (1)" }));
    expect(screen.getByRole("button", { name: "Needs you (1)" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("Export CSV")).toBeInTheDocument();
    expect(screen.queryByText("Fix the parser")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Active (2)" }));
    expect(screen.getByText("Set up environment")).toBeInTheDocument();
    expect(screen.queryByText("Fix the parser")).not.toBeInTheDocument();
  });

  it("renames a quick conversation inline; other kinds have no rename", async () => {
    const p = props();
    render(<WorkList {...p} />);

    expect(screen.getAllByLabelText("Rename session")).toHaveLength(1);
    await userEvent.click(screen.getByLabelText("Rename session"));
    const input = screen.getByLabelText("Session title");
    await userEvent.clear(input);
    await userEvent.type(input, "Renamed{Enter}");
    expect(p.onRename).toHaveBeenCalledWith("s1", "Renamed");
  });

  it("confirms before deleting a conversation", async () => {
    const p = props();
    render(<WorkList {...p} />);

    await userEvent.click(screen.getByLabelText("Delete session"));
    expect(screen.getByText("Delete session")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(p.onDelete).toHaveBeenCalledWith("s1");
  });

  it("shows Load more when there are more conversations", async () => {
    const p = props({ hasMore: true });
    render(<WorkList {...p} />);
    await userEvent.click(screen.getByRole("button", { name: "Load more conversations" }));
    expect(p.onLoadMore).toHaveBeenCalledTimes(1);
  });

  it("renders an error state", () => {
    render(<WorkList {...props({ items: [], error: "Boom" })} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Boom");
  });
});
