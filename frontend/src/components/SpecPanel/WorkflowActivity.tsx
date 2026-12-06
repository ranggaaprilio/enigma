import { AlertCircle } from "lucide-react";

import type { SpecPhaseName } from "../../lib/api";
import { SpecStatusBadge } from "./badges";
import { PhaseDetail } from "./PhaseDetail";
import { PullRequestBar } from "./PullRequestBar";
import { QaGateCard, qaGateSatisfied, qaGateVisible } from "./QaGateCard";
import type { WorkflowApi } from "./useWorkflow";

/**
 * Plan 14 E4: a planned work item in the detail panel: the workflow's header, its QA gate and
 * the selected phase (artifact, open questions, Approve / Request changes / Stop). The phase is
 * chosen in the stepper above the Floor; this was `WorkflowDetail` below the Spec page's list.
 */
export function WorkflowActivity({
  workspaceId,
  qaBeforeImplement,
  api,
  phase,
}: {
  workspaceId: string;
  /** The workspace option (Plan 12 C4b): implement waits for approved QA probes. */
  qaBeforeImplement: boolean;
  api: WorkflowApi;
  phase: SpecPhaseName;
}) {
  const { workflow } = api;
  if (!workflow) return null;

  const activePhaseRow = workflow.phases.find((row) => row.phase === phase);
  const phasesApproved = api.isApproved("plan") && api.isApproved("tasks");
  const qaSatisfied = qaGateSatisfied(qaBeforeImplement, workflow);
  const notice = api.retryNotice ?? api.actionError;

  return (
    <div className="flex flex-col gap-4 p-4">
      <div className="rounded-md border border-line bg-white p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h3 className="truncate text-base font-semibold text-ink">{workflow.feature_name}</h3>
            <p className="mt-1 text-sm text-muted">
              Branch <code className="rounded bg-panel px-1.5 py-0.5 text-xs">{workflow.branch}</code>{" "}
              · {workflow.spec_dir}
            </p>
          </div>
          <SpecStatusBadge status={workflow.status} />
        </div>

        {workflow.status === "completed" && (
          <PullRequestBar
            workspaceId={workspaceId}
            workflowId={workflow.id}
            pullRequest={workflow.pull_request ?? null}
            onOpened={() => void api.refresh()}
          />
        )}
      </div>

      {notice && (
        <div className="flex items-center gap-2 rounded-md border border-danger/30 bg-[#fff5f2] px-3 py-2 text-sm text-danger">
          <AlertCircle className="h-4 w-4" />
          {notice}
        </div>
      )}

      {qaGateVisible(qaBeforeImplement, workflow) && (
        <QaGateCard
          workspaceId={workspaceId}
          workflow={workflow}
          tasksApproved={api.isApproved("tasks")}
          onChanged={api.setWorkflow}
        />
      )}

      {activePhaseRow && (
        <PhaseDetail
          workspaceId={workspaceId}
          workflow={workflow}
          phase={activePhaseRow}
          busy={api.busyPhase === phase}
          canRun={api.canRun(phase)}
          implementUnlocked={phasesApproved && qaSatisfied}
          implementLockReason={
            phasesApproved ? "Approve the QA probes first" : "Approve the plan and tasks phases first"
          }
          onRun={() => void api.run(phase)}
          onApprove={() => void api.approve(phase)}
          onStop={() => void api.stop(phase)}
          onRequestChanges={(notes) => void api.requestChanges(phase, notes)}
          onSubmitAnswers={(answers) => void api.submitAnswers(answers)}
          onWorkflowChanged={() => void api.refresh()}
        />
      )}
    </div>
  );
}
