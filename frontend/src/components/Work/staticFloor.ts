/**
 * Plan 14 E4: floors drawn without a conversation. Before `implement` a workflow has no
 * conversation (only implement does, gotcha 51), so the developer station stands for the phase
 * that is running and the other roles are idle; a setup run, or any run shown alone, is its own
 * role's station.
 */
import type { AgentFloorResponse, AgentRunResponse, SpecWorkflowResponse } from "../../lib/api";

function floorOf(runs: AgentFloorResponse["runs"]): AgentFloorResponse {
  return { session_id: "", runs, requests: [], verification: null, probes_count: 0 };
}

export function plannedFloor(workflow: SpecWorkflowResponse): AgentFloorResponse {
  const withRun = workflow.phases.filter((phase) => phase.agent_run_id);
  const running = withRun.find((phase) => phase.status === "running");
  if (running?.agent_run_id) {
    return floorOf([
      {
        id: running.agent_run_id,
        role: "developer",
        status: "executing",
        started_at: running.updated_at,
        completed_at: null,
      },
    ]);
  }
  // Between phases the developer station shows how the latest phase's run ended.
  const latest = [...withRun].sort((a, b) => b.updated_at.localeCompare(a.updated_at))[0];
  if (!latest?.agent_run_id) return floorOf([]);
  return floorOf([
    {
      id: latest.agent_run_id,
      role: "developer",
      status: latest.status === "error" ? "error" : "completed",
      started_at: latest.updated_at,
      completed_at: latest.updated_at,
    },
  ]);
}

export function runFloor(run: AgentRunResponse): AgentFloorResponse {
  return floorOf([
    {
      id: run.id,
      role: run.role ?? "developer",
      status: run.status,
      started_at: run.started_at,
      completed_at: run.completed_at,
    },
  ]);
}
