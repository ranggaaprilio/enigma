import { useEffect, useState } from "react";
import { CheckCircle2, Loader2, Pencil, RotateCcw } from "lucide-react";

import { InfoTip } from "../ui/InfoTip";

import {
  ApiError,
  approveSpecQa,
  retrySpecQa,
  type SpecQaProbeEdit,
  type SpecQaStatus,
  type SpecWorkflowResponse,
  type VerificationProbe,
} from "../../lib/api";
import { AgentRunLink } from "../AgentRunLink";
import { ProbeEditor, type ProbeDraft } from "../verification/ProbeEditor";

const STATUS_LABEL: Record<SpecQaStatus, string> = {
  none: "No probes yet",
  running: "QA is writing probes",
  proposed: "Waiting for your approval",
  approved: "Approved",
};

/** Whether the card has anything to show: the option is on, or a QA run left something. */
export function qaGateVisible(optionOn: boolean, workflow: SpecWorkflowResponse): boolean {
  return optionOn || (workflow.qa_status ?? "none") !== "none" || Boolean(workflow.qa_note);
}

/** Mirrors the server's gate (`spec_qa.gate_blocker`); the server stays the judge. */
export function qaGateSatisfied(optionOn: boolean, workflow: SpecWorkflowResponse): boolean {
  const status = workflow.qa_status ?? "none";
  if (!optionOn || status === "approved") return true;
  // A note means QA was asked for and has not delivered: that still gates.
  return status === "none" && implemented(workflow) && !workflow.qa_note;
}

function implemented(workflow: SpecWorkflowResponse): boolean {
  return Boolean(workflow.phases.find((phase) => phase.phase === "implement")?.agent_run_id);
}

/** What a probe sends besides its method and path. Values are the QA model's text: shown as
 * text only, cut short. Header values arrive masked, so only their names are listed. */
function probeExtras(probe: VerificationProbe): string[] {
  const cut = (value: unknown) => {
    const text = JSON.stringify(value);
    return text.length > 200 ? `${text.slice(0, 200)}…` : text;
  };
  const extras: string[] = [];
  if (probe.body != null) extras.push(`body ${cut(probe.body)}`);
  const headers = Object.keys(probe.headers ?? {});
  if (headers.length > 0) extras.push(`headers ${headers.join(", ")}`);
  if (probe.expect_json_contains != null) {
    extras.push(`answer contains ${cut(probe.expect_json_contains)}`);
  }
  return extras;
}

function toDrafts(probes: VerificationProbe[]): ProbeDraft[] {
  return probes.map((probe, index) => ({
    method: probe.method,
    path: probe.path,
    expectStatus: String(probe.expect_status),
    index,
  }));
}

/** An edited row keeps the rest of the probe it came from (body, headers, JSON expectation);
 * `index` lets the server restore header values, which arrive masked. */
function toEdits(drafts: ProbeDraft[], probes: VerificationProbe[]): SpecQaProbeEdit[] {
  return drafts.map((draft) => {
    const edited = {
      method: draft.method,
      path: draft.path.trim(),
      expect_status: Number(draft.expectStatus),
    };
    return draft.index === undefined
      ? edited
      : { ...probes[draft.index], ...edited, index: draft.index };
  });
}

/**
 * Plan 12 C4b: the QA gate between `tasks` and `implement`. Shows the gate's status, the probes
 * the QA role proposed, and lets the owner edit, approve or re-run them.
 */
export function QaGateCard({
  workspaceId,
  workflow,
  tasksApproved,
  onChanged,
}: {
  workspaceId: string;
  workflow: SpecWorkflowResponse;
  tasksApproved: boolean;
  onChanged: (workflow: SpecWorkflowResponse) => void;
}) {
  const status = workflow.qa_status ?? "none";
  const probes = workflow.qa_probes ?? [];
  const [drafts, setDrafts] = useState<ProbeDraft[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Approved probes implement already ran with stay (the server refuses a retry then).
  const canRetry =
    status !== "running" && tasksApproved && !(status === "approved" && implemented(workflow));

  // A draft belongs to the list it was made from: a new list, or a gate that moved on, drops it.
  useEffect(() => {
    setDrafts(null);
  }, [status, workflow.qa_agent_run_id]);

  async function act(action: () => Promise<SpecWorkflowResponse>, fallback: string) {
    setBusy(true);
    setError(null);
    try {
      onChanged(await action());
      setDrafts(null);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : fallback);
    } finally {
      setBusy(false);
    }
  }

  const approve = () =>
    act(
      () =>
        approveSpecQa(
          workspaceId,
          workflow.id,
          drafts ? toEdits(drafts, probes) : undefined,
          workflow.qa_agent_run_id,
        ),
      "Failed to approve the probes",
    );
  const retry = () => act(() => retrySpecQa(workspaceId, workflow.id), "Failed to start QA");

  return (
    <section
      aria-label="QA probes"
      className="rounded-md border border-line bg-white p-5 shadow-soft"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <h3 className="flex items-center gap-1 text-base font-semibold text-ink">
            QA probes <InfoTip term="QA gate" />
          </h3>
          <span className="inline-flex items-center gap-1.5 rounded-full border border-line px-2.5 py-0.5 text-xs font-semibold text-body">
            {status === "running" && <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />}
            {STATUS_LABEL[status]}
          </span>
        </div>
        <div className="flex items-center gap-2">
          {status === "proposed" && (
            <>
              <button
                type="button"
                onClick={() => void approve()}
                disabled={busy || (drafts !== null && drafts.length === 0)}
                className="inline-flex items-center gap-1.5 rounded-md bg-signal px-3 py-1.5 text-sm font-semibold text-white transition hover:opacity-90 disabled:opacity-50"
              >
                <CheckCircle2 className="h-4 w-4" aria-hidden="true" /> Approve probes
              </button>
              <button
                type="button"
                onClick={() => setDrafts(drafts ? null : toDrafts(probes))}
                disabled={busy}
                className="inline-flex items-center gap-1.5 rounded-md border border-line px-3 py-1.5 text-sm font-semibold text-body transition hover:bg-panel disabled:opacity-50"
              >
                <Pencil className="h-4 w-4" aria-hidden="true" />
                {drafts ? "Cancel edit" : "Edit"}
              </button>
            </>
          )}
          {canRetry && (
            <button
              type="button"
              onClick={() => void retry()}
              disabled={busy}
              className="inline-flex items-center gap-1.5 rounded-md border border-line px-3 py-1.5 text-sm font-semibold text-body transition hover:bg-panel disabled:opacity-50"
            >
              <RotateCcw className="h-4 w-4" aria-hidden="true" />
              {status === "none" ? "Run QA" : "Run QA again"}
            </button>
          )}
        </div>
      </div>

      <p className="mt-2 text-sm text-muted">
        After tasks is approved, the QA role proposes API probes from the spec, plan and tasks.
        Implement starts only once you approve them, and its verification sends them to the app.
      </p>
      {status === "running" && workflow.qa_agent_run_id && (
        <p className="mt-2 text-sm text-body">
          The QA run is reading the artifacts.{" "}
          <AgentRunLink runId={workflow.qa_agent_run_id}>Open its run</AgentRunLink>
        </p>
      )}
      {workflow.qa_note && <p className="mt-2 text-sm text-danger">{workflow.qa_note}</p>}
      {status === "none" && !workflow.qa_note && !tasksApproved && (
        <p className="mt-2 text-sm text-body">QA starts when the tasks phase is approved.</p>
      )}
      {error && <p className="mt-2 text-sm text-danger">{error}</p>}

      {drafts ? (
        <div className="mt-3">
          <ProbeEditor probes={drafts} onChange={setDrafts} legend="Probes to approve" />
        </div>
      ) : (
        probes.length > 0 && (
          <ul className="mt-3 space-y-1">
            {probes.map((probe, index) => (
              <li key={index} className="text-sm text-body">
                <div className="flex flex-wrap items-center gap-2">
                  <code className="rounded bg-panel px-1.5 py-0.5 text-xs">
                    {probe.method} {probe.path}
                  </code>
                  <span className="text-muted">expects {probe.expect_status}</span>
                </div>
                {probeExtras(probe).map((extra) => (
                  <p key={extra} className="mt-0.5 break-all font-mono text-xs text-muted">
                    {extra}
                  </p>
                ))}
              </li>
            ))}
          </ul>
        )
      )}
    </section>
  );
}
