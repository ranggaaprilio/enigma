import { describe, expect, it } from "vitest";

import type { SpecPhaseResponse, SpecWorkflowResponse } from "../../lib/api";
import { plannedFloor } from "./staticFloor";

function phase(name: SpecPhaseResponse["phase"], status: SpecPhaseResponse["status"], runId: string | null, at: string) {
  return { phase: name, status, agent_run_id: runId, updated_at: at } as SpecPhaseResponse;
}

function workflow(phases: SpecPhaseResponse[]): SpecWorkflowResponse {
  return { id: "wf-1", phases } as SpecWorkflowResponse;
}

describe("plannedFloor", () => {
  it("puts the running phase's run on the developer station", () => {
    const floor = plannedFloor(
      workflow([
        phase("constitution", "completed", "run-1", "2026-12-06T10:00:00Z"),
        phase("specify", "running", "run-2", "2026-12-06T10:05:00Z"),
      ]),
    );
    expect(floor.runs).toEqual([expect.objectContaining({ id: "run-2", role: "developer", status: "executing" })]);
  });

  it("between phases, shows how the latest phase's run ended", () => {
    const floor = plannedFloor(
      workflow([
        phase("constitution", "completed", "run-1", "2026-12-06T10:00:00Z"),
        phase("specify", "approved", "run-2", "2026-12-06T10:05:00Z"),
        phase("clarify", "pending", null, "2026-12-06T09:00:00Z"),
      ]),
    );
    expect(floor.runs).toEqual([expect.objectContaining({ id: "run-2", status: "completed" })]);

    const failed = plannedFloor(workflow([phase("plan", "error", "run-3", "2026-12-06T11:00:00Z")]));
    expect(failed.runs[0].status).toBe("error");
  });

  it("has no run before the first phase starts", () => {
    expect(plannedFloor(workflow([phase("constitution", "pending", null, "2026-12-06T10:00:00Z")])).runs).toEqual([]);
  });
});
