import { ShieldCheck } from "lucide-react";

import type { SpecPhaseName, SpecPhaseStatus, SpecWorkflowResponse } from "../../lib/api";
import { InfoTip } from "../ui/InfoTip";
import { PhaseStatusIcon } from "./badges";
import { PHASE_LABELS, PHASE_ORDER } from "./phases";
import { qaGateVisible } from "./QaGateCard";

const STATUS_TEXT: Record<SpecPhaseStatus, string> = {
  pending: "not run",
  running: "running",
  awaiting_review: "waiting for review",
  approved: "approved",
  changes_requested: "changes requested",
  completed: "completed",
  error: "error",
};

const QA_TEXT: Record<string, string> = {
  none: "not run",
  running: "QA is writing probes",
  proposed: "waiting for your approval",
  approved: "approved",
};

const step =
  "flex min-h-[32px] items-center gap-1.5 rounded-full border px-2.5 py-1 text-sm transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary";

/**
 * Plan 14 E4: a planned work item's phases above the Floor. Each step is a button that shows
 * the phase in the detail panel (`aria-pressed`); the workflow's current phase carries
 * `aria-current="step"`. With the workspace's QA gate on, the gate sits between tasks and
 * implement.
 */
export function PhaseStepper({
  workflow,
  qaBeforeImplement,
  selected,
  onSelect,
  framed = true,
}: {
  /** Without a frame when it sits inside another box (the Floor page's Activity panel). */
  framed?: boolean;
  workflow: SpecWorkflowResponse;
  qaBeforeImplement: boolean;
  selected: SpecPhaseName;
  onSelect: (phase: SpecPhaseName) => void;
}) {
  const showQa = qaGateVisible(qaBeforeImplement, workflow);
  return (
    <nav aria-label="Phases" className={framed ? "rounded-md border border-line bg-white p-3" : "bg-white px-4 py-3"}>
      <ol className="flex flex-wrap items-center gap-1.5">
        {PHASE_ORDER.map((name) => {
          const status = workflow.phases.find((phase) => phase.phase === name)?.status ?? "pending";
          const pressed = selected === name;
          return (
            <li key={name} className="flex items-center gap-1.5">
              {name === "implement" && showQa && <QaStep status={workflow.qa_status ?? "none"} />}
              <button
                type="button"
                onClick={() => onSelect(name)}
                aria-pressed={pressed}
                aria-current={workflow.current_phase === name ? "step" : undefined}
                aria-label={`${PHASE_LABELS[name]}, ${STATUS_TEXT[status]}`}
                className={`${step} ${
                  pressed ? "border-ink bg-ink text-white" : "border-line bg-white text-body hover:bg-panel"
                }`}
              >
                <PhaseStatusIcon status={status} muted={pressed} />
                {PHASE_LABELS[name]}
              </button>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

function QaStep({ status }: { status: string }) {
  return (
    <span className="flex items-center gap-0.5">
      <span className="flex items-center gap-1 rounded-full border border-dashed border-line-strong px-2 py-1 text-xs font-semibold text-body">
        <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
        QA
        <span className="sr-only">gate, {QA_TEXT[status] ?? status}</span>
      </span>
      <InfoTip term="QA gate" />
    </span>
  );
}
