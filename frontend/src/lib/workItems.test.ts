import { describe, expect, it } from "vitest";

import type { AgentRunResponse, AgentSessionResponse, SpecWorkflowResponse } from "./api";
import { buildWorkItems, filterWorkItems, phaseSessionIds } from "./workItems";

const session = (id: string, updated: string, title: string | null = "Chat"): AgentSessionResponse => ({
  id,
  workspace_id: "ws",
  user_id: "u",
  title,
  status: "active",
  created_at: updated,
  updated_at: updated,
});

const run = (overrides: Partial<AgentRunResponse>): AgentRunResponse => ({
  id: "run",
  workspace_id: "ws",
  user_id: "u",
  session_id: null,
  role: "developer",
  prompt: "",
  status: "completed",
  provider: "mock",
  model: "m",
  tokens_used: 0,
  input_tokens: 0,
  output_tokens: 0,
  estimated_cost: 0,
  started_at: "2026-12-01T00:00:00Z",
  completed_at: null,
  error_message: null,
  ...overrides,
});

const workflow = (overrides: Partial<SpecWorkflowResponse>): SpecWorkflowResponse => ({
  id: "wf",
  workspace_id: "ws",
  user_id: "u",
  feature_name: "Export CSV",
  feature_slug: "001-export-csv",
  description: "",
  branch: "001-export-csv",
  spec_dir: "specs/001-export-csv",
  worktree_path: null,
  status: "pending",
  current_phase: "constitution",
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
  phases: [],
  ...overrides,
});

const empty = { sessions: [], workflows: [], setupRuns: [], recentRuns: [] };

describe("buildWorkItems", () => {
  it("merges the three kinds, newest activity first", () => {
    const items = buildWorkItems({
      sessions: [session("s1", "2026-12-02T00:00:00Z")],
      workflows: [workflow({ updated_at: "2026-12-03T00:00:00Z" })],
      setupRuns: [run({ id: "setup", role: "devops", started_at: "2026-12-01T00:00:00Z" })],
      recentRuns: [],
    });

    expect(items.map((item) => item.kind)).toEqual(["planned", "quick", "setup"]);
    expect(items.map((item) => item.title)).toEqual(["Export CSV", "Chat", "Set up environment"]);
  });

  it("shows an implement phase's conversation under its workflow, never as a quick item", () => {
    const owned = workflow({
      phases: [
        {
          id: "p",
          workflow_id: "wf",
          phase: "implement",
          status: "running",
          artifact_path: null,
          agent_run_id: "r",
          session_id: "phase-session",
          reviewed_by: null,
          reviewed_at: null,
          review_notes: null,
          attempt: 1,
          created_at: "",
          updated_at: "",
        },
      ],
    });

    const items = buildWorkItems({
      ...empty,
      sessions: [session("phase-session", "2026-12-04T00:00:00Z"), session("s1", "2026-12-02T00:00:00Z")],
      workflows: [owned],
    });

    expect(phaseSessionIds([owned])).toEqual(new Set(["phase-session"]));
    expect(items.filter((item) => item.kind === "quick").map((item) => item.id)).toEqual(["s1"]);
  });

  it("gives a conversation its newest run's status and activity", () => {
    const items = buildWorkItems({
      ...empty,
      sessions: [session("s1", "2026-12-01T00:00:00Z", null), session("s2", "2026-12-02T00:00:00Z")],
      recentRuns: [
        run({ id: "old", session_id: "s1", status: "error", started_at: "2026-12-01T01:00:00Z" }),
        run({ id: "new", session_id: "s1", status: "executing", started_at: "2026-12-03T00:00:00Z" }),
      ],
    });

    expect(items[0]).toMatchObject({ id: "s1", status: "working", title: "Untitled session" });
    expect(items[1]).toMatchObject({ id: "s2", status: "idle" });
  });

  it("maps a workflow's state, and its QA gate, to a status", () => {
    const status = (overrides: Partial<SpecWorkflowResponse>) =>
      buildWorkItems({ ...empty, workflows: [workflow(overrides)] })[0].status;

    expect(status({ status: "running" })).toBe("working");
    expect(status({ status: "pending", qa_status: "running" })).toBe("working");
    expect(status({ status: "awaiting_review" })).toBe("needs_you");
    expect(status({ status: "pending", qa_status: "proposed" })).toBe("needs_you");
    expect(status({ status: "completed" })).toBe("done");
    expect(status({ status: "error" })).toBe("error");
    expect(status({ status: "pending" })).toBe("idle");
  });

  it("maps a setup run's state to a status", () => {
    const status = (value: AgentRunResponse["status"]) =>
      buildWorkItems({ ...empty, setupRuns: [run({ status: value, role: "devops" })] })[0].status;

    expect(status("thinking")).toBe("working");
    expect(status("completed")).toBe("done");
    expect(status("stopped")).toBe("done");
    expect(status("error")).toBe("error");
  });
});

describe("filterWorkItems", () => {
  const items = buildWorkItems({
    ...empty,
    workflows: [
      workflow({ id: "a", status: "awaiting_review" }),
      workflow({ id: "b", status: "running" }),
      workflow({ id: "c", status: "completed" }),
    ],
  });

  it("keeps everything, what needs you, or what is active", () => {
    expect(filterWorkItems(items, "all")).toHaveLength(3);
    expect(filterWorkItems(items, "needs_you").map((item) => item.id)).toEqual(["a"]);
    expect(filterWorkItems(items, "active").map((item) => item.id).sort()).toEqual(["a", "b"]);
  });
});
