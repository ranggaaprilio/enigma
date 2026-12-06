import { describe, expect, it } from "vitest";

import type { ReviewQueueItem, SpecWorkflowResponse, VerificationRunResponse } from "./api";
import { applyGates, buildGates, refOfVerification, type GateContext } from "./workGates";
import type { WorkItem } from "./workItems";

const WS = "ws-1";

function queued(overrides: Partial<ReviewQueueItem>): ReviewQueueItem {
  return {
    type: "verification_run",
    id: "v-1",
    workspace_id: WS,
    workspace_name: "Demo",
    title: "Change",
    source: "agent_run",
    source_agent_run_id: null,
    spec_workflow_id: null,
    phase: null,
    updated_at: "2026-12-06T10:00:00Z",
    ...overrides,
  };
}

const implementWorkflow = {
  id: "wf-1",
  phases: [{ phase: "implement", session_id: "s-impl" }],
} as unknown as SpecWorkflowResponse;

const context: GateContext = {
  workflows: [implementWorkflow],
  sessionOfRun: new Map([
    ["run-quick", "s-quick"],
    ["run-impl", "s-impl"],
    ["run-busy", "s-busy"],
  ]),
};

describe("buildGates", () => {
  it("matches every kind of gate to its work item and drops other workspaces'", () => {
    const gates = buildGates(
      [
        queued({ id: "v-quick", source_agent_run_id: "run-quick" }),
        queued({ id: "v-impl", source_agent_run_id: "run-impl" }),
        queued({ id: "v-spec", source: "spec_workflow", spec_workflow_id: "wf-2" }),
        queued({ id: "v-setup", source: "setup" }),
        queued({ id: "p-1", type: "spec_phase", spec_workflow_id: "wf-3", phase: "plan" }),
        queued({ id: "wf-4", type: "spec_qa", spec_workflow_id: null }),
        queued({ id: "v-other", workspace_id: "ws-2", source_agent_run_id: "run-quick" }),
      ],
      WS,
      [{ id: "v-setup", setup_agent_run_id: "run-setup" } as VerificationRunResponse],
      context,
    );
    expect(gates.map((gate) => [gate.item.id, gate.ref, gate.label])).toEqual([
      ["v-quick", { kind: "quick", id: "s-quick" }, "Verification"],
      ["v-impl", { kind: "planned", id: "wf-1" }, "Verification"],
      ["v-spec", { kind: "planned", id: "wf-2" }, "Verification"],
      ["v-setup", { kind: "setup", id: "run-setup" }, "Setup proof"],
      ["p-1", { kind: "planned", id: "wf-3" }, "Phase: plan"],
      ["wf-4", { kind: "planned", id: "wf-4" }, "QA probes"],
    ]);
  });

  it("keeps a gate whose work item it cannot find, without a ref", () => {
    const [gate] = buildGates([queued({ source: "manual" })], WS, [], context);
    expect(gate.ref).toBeNull();
    expect(refOfVerification({ source_agent_run_id: "run-unknown" }, context)).toBeNull();
  });
});

describe("applyGates", () => {
  const item = (id: string, status: WorkItem["status"]) =>
    ({ kind: "quick", id, title: id, activity: "", status }) as WorkItem;

  it("marks the item a gate waits on, but never one that is working", () => {
    const gates = buildGates(
      [
        queued({ id: "v-1", source_agent_run_id: "run-quick" }),
        queued({ id: "v-2", source_agent_run_id: "run-busy" }),
      ],
      WS,
      [],
      context,
    );
    const result = applyGates(
      [item("s-quick", "done"), item("s-busy", "working"), item("s-other", "done")],
      gates,
    );
    expect(result.map((entry) => entry.status)).toEqual(["needs_you", "working", "done"]);
  });
});
