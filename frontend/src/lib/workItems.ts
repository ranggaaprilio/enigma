/**
 * Plan 14 E4: the Work list as plain data. A work item is a quick conversation, a planned Spec
 * Kit workflow or a setup run, built from the three lists the API already has and sorted by last
 * activity. An implement phase's conversation belongs to its workflow and is never a quick item.
 */
import type {
  AgentRunResponse,
  AgentRunStatus,
  AgentSessionResponse,
  SpecWorkflowResponse,
} from "./api";

export type WorkStatus = "working" | "needs_you" | "done" | "error" | "idle";

export const WORK_STATUS_LABEL: Record<WorkStatus, string> = {
  working: "Working",
  needs_you: "Needs you",
  done: "Done",
  error: "Error",
  idle: "Idle",
};

type Common = { id: string; title: string; activity: string; status: WorkStatus };

export type WorkItem =
  | (Common & { kind: "quick"; session: AgentSessionResponse })
  | (Common & { kind: "planned"; workflow: SpecWorkflowResponse })
  | (Common & { kind: "setup"; run: AgentRunResponse });

export type WorkFilter = "all" | "needs_you" | "active";

function runStatus(status: AgentRunStatus): WorkStatus {
  if (status === "thinking" || status === "executing") return "working";
  if (status === "error") return "error";
  return "done";
}

function workflowStatus(workflow: SpecWorkflowResponse): WorkStatus {
  if (workflow.status === "running" || workflow.qa_status === "running") return "working";
  if (workflow.status === "awaiting_review" || workflow.qa_status === "proposed") return "needs_you";
  if (workflow.status === "completed") return "done";
  if (workflow.status === "error") return "error";
  return "idle";
}

/** The newer of two ISO times; an empty or unparsable one loses. */
function later(a: string, b: string | null | undefined): string {
  if (!b) return a;
  const ta = Date.parse(a);
  const tb = Date.parse(b);
  if (Number.isNaN(tb)) return a;
  return Number.isNaN(ta) || tb > ta ? b : a;
}

/** The conversations that belong to a workflow (an implement phase's), never quick items. */
export function phaseSessionIds(workflows: SpecWorkflowResponse[]): Set<string> {
  const ids = new Set<string>();
  for (const workflow of workflows) {
    for (const phase of workflow.phases) {
      if (phase.session_id) ids.add(phase.session_id);
    }
  }
  return ids;
}

export function buildWorkItems({
  sessions,
  workflows,
  setupRuns,
  recentRuns,
}: {
  sessions: AgentSessionResponse[];
  workflows: SpecWorkflowResponse[];
  setupRuns: AgentRunResponse[];
  /** Recent developer runs: a conversation's status is its newest run's. */
  recentRuns: AgentRunResponse[];
}): WorkItem[] {
  const owned = phaseSessionIds(workflows);
  const newestRun = new Map<string, AgentRunResponse>();
  for (const run of recentRuns) {
    if (!run.session_id) continue;
    const seen = newestRun.get(run.session_id);
    if (!seen || Date.parse(run.started_at) > Date.parse(seen.started_at)) {
      newestRun.set(run.session_id, run);
    }
  }

  const items: WorkItem[] = [];
  for (const session of sessions) {
    if (owned.has(session.id)) continue;
    const run = newestRun.get(session.id);
    items.push({
      kind: "quick",
      id: session.id,
      title: session.title || "Untitled session",
      activity: later(session.updated_at, run ? (run.completed_at ?? run.started_at) : null),
      status: run ? runStatus(run.status) : "idle",
      session,
    });
  }
  for (const workflow of workflows) {
    items.push({
      kind: "planned",
      id: workflow.id,
      title: workflow.feature_name,
      activity: workflow.updated_at,
      status: workflowStatus(workflow),
      workflow,
    });
  }
  for (const run of setupRuns) {
    items.push({
      kind: "setup",
      id: run.id,
      title: "Set up environment",
      activity: run.completed_at ?? run.started_at,
      status: runStatus(run.status),
      run,
    });
  }
  return items.sort((a, b) => (Date.parse(b.activity) || 0) - (Date.parse(a.activity) || 0));
}

export function filterWorkItems(items: WorkItem[], filter: WorkFilter): WorkItem[] {
  if (filter === "needs_you") return items.filter((item) => item.status === "needs_you");
  if (filter === "active") {
    return items.filter((item) => item.status === "working" || item.status === "needs_you");
  }
  return items;
}
