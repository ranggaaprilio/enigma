/**
 * Plan 14 E5: the gates waiting for a person, as plain data. Each entry of the review queue
 * (`GET /dashboard/review-queue`, already scoped by the server to what the caller may decide) is
 * matched to the work item it belongs to, so the Floor can show it there and the Work list can
 * say *Needs you* from the same data.
 */
import type { ReviewQueueItem, SpecWorkflowResponse, VerificationRunResponse } from "./api";
import type { WorkItem } from "./workItems";

/** A work item by kind and id (`setup` is its run's id). */
export type WorkRef = { kind: WorkItem["kind"]; id: string };

export type Gate = {
  item: ReviewQueueItem;
  /** `null` when the work item could not be found from what the page has loaded. */
  ref: WorkRef | null;
  /** What waits: "Verification", "Setup proof", "Phase: plan", "QA probes". */
  label: string;
};

type Links = Pick<VerificationRunResponse, "source_agent_run_id"> &
  Partial<Pick<VerificationRunResponse, "spec_workflow_id" | "setup_agent_run_id">>;

export type GateContext = {
  workflows: SpecWorkflowResponse[];
  /** Agent run id → its conversation, from the runs the page has loaded. */
  sessionOfRun: Map<string, string>;
};

/** The workflow whose implement phase owns this conversation, if any. */
export function workflowOfSession(workflows: SpecWorkflowResponse[], sessionId: string) {
  return workflows.find((workflow) => workflow.phases.some((phase) => phase.session_id === sessionId));
}

/** A conversation is a quick item unless an implement phase owns it (gotcha 51). */
export function refOfSession(workflows: SpecWorkflowResponse[], sessionId: string): WorkRef {
  const owner = workflowOfSession(workflows, sessionId);
  return owner ? { kind: "planned", id: owner.id } : { kind: "quick", id: sessionId };
}

/** The work item a verification run judges, from its links. */
export function refOfVerification(run: Links, context: GateContext): WorkRef | null {
  if (run.spec_workflow_id) return { kind: "planned", id: run.spec_workflow_id };
  if (run.setup_agent_run_id) return { kind: "setup", id: run.setup_agent_run_id };
  if (run.source_agent_run_id) {
    const session = context.sessionOfRun.get(run.source_agent_run_id);
    if (session) return refOfSession(context.workflows, session);
  }
  return null;
}

function labelOf(item: ReviewQueueItem): string {
  if (item.type === "spec_phase") return `Phase: ${item.phase ?? "phase"}`;
  if (item.type === "spec_qa") return "QA probes";
  return item.source === "setup" ? "Setup proof" : "Verification";
}

/** This workspace's gates, each with its work item when it can be found. */
export function buildGates(
  queue: ReviewQueueItem[],
  workspaceId: string,
  verificationRuns: VerificationRunResponse[],
  context: GateContext,
): Gate[] {
  const runs = new Map(verificationRuns.map((run) => [run.id, run]));
  return queue
    .filter((item) => item.workspace_id === workspaceId)
    .map((item) => {
      let ref: WorkRef | null;
      if (item.type === "spec_phase" || item.type === "spec_qa") {
        const workflowId = item.spec_workflow_id ?? (item.type === "spec_qa" ? item.id : null);
        ref = workflowId ? { kind: "planned", id: workflowId } : null;
      } else {
        // The queue has no setup link: the workspace's run list does.
        const run = runs.get(item.id);
        ref = refOfVerification(
          {
            source_agent_run_id: item.source_agent_run_id,
            spec_workflow_id: item.spec_workflow_id,
            setup_agent_run_id: run?.setup_agent_run_id ?? null,
          },
          context,
        );
      }
      return { item, ref, label: labelOf(item) };
    });
}

export function sameRef(ref: WorkRef | null, kind: WorkItem["kind"], id: string): boolean {
  return ref !== null && ref.kind === kind && ref.id === id;
}

/** A work item a gate waits on is *Needs you*, unless it is working. */
export function applyGates(items: WorkItem[], gates: Gate[]): WorkItem[] {
  if (gates.length === 0) return items;
  return items.map((item) =>
    item.status !== "working" &&
    item.status !== "needs_you" &&
    gates.some((gate) => sameRef(gate.ref, item.kind, item.id))
      ? { ...item, status: "needs_you" }
      : item,
  );
}
