import { useCallback, useEffect, useRef, useState } from "react";

import {
  ApiError,
  approveSpecPhase,
  getSpecWorkflow,
  requestSpecChanges,
  runSpecPhase,
  stopSpecPhase,
  submitAnalyzeAnswers,
  type SpecPhaseName,
  type SpecWorkflowResponse,
} from "../../lib/api";
import { useRetryCountdown } from "../../lib/useRetryCountdown";
import { ACTIVE_WORKFLOW_STATUSES, PHASE_ORDER, PREREQUISITES } from "./phases";

/** The newer of the list's copy and the one this hook last read (the list polls too). */
function newest(own: SpecWorkflowResponse | null, given: SpecWorkflowResponse | null) {
  if (!given) return null;
  if (!own || own.id !== given.id) return given;
  return Date.parse(given.updated_at) > Date.parse(own.updated_at) ? given : own;
}

/**
 * Plan 14 E4: one Spec Kit workflow's state and actions, shared by the phase stepper above the
 * Floor and the phase detail in the detail panel (both were `WorkflowDetail`). Polls while a
 * phase or the QA run is running; `onShowPhase` is asked to show the phase an action ran.
 */
export function useWorkflow({
  workspaceId,
  workflow: given,
  onUpdated,
  onShowPhase,
}: {
  workspaceId: string;
  workflow: SpecWorkflowResponse | null;
  onUpdated: (workflow: SpecWorkflowResponse) => void;
  onShowPhase: (phase: SpecPhaseName) => void;
}) {
  const [own, setOwn] = useState<SpecWorkflowResponse | null>(given);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyPhase, setBusyPhase] = useState<SpecPhaseName | null>(null);
  const { waiting: retryWaiting, notice: retryNotice, arm: armRetry } = useRetryCountdown();
  const workflow = newest(own, given);
  const workflowId = workflow?.id ?? null;

  const onUpdatedRef = useRef(onUpdated);
  useEffect(() => {
    onUpdatedRef.current = onUpdated;
  }, [onUpdated]);

  // Another workflow: nothing of the last one's busy state or error carries over.
  useEffect(() => {
    setActionError(null);
    setBusyPhase(null);
  }, [workflowId]);

  const setWorkflow = useCallback((updated: SpecWorkflowResponse) => {
    setOwn(updated);
    onUpdatedRef.current(updated);
  }, []);

  const refresh = useCallback(async () => {
    if (!workflowId) return;
    try {
      setWorkflow(await getSpecWorkflow(workspaceId, workflowId));
    } catch {
      // transient; the next poll will retry
    }
  }, [workspaceId, workflowId, setWorkflow]);

  // Poll while the workflow has a phase running so the finalizer's transition to
  // awaiting_review/completed is reflected without a manual refresh.
  // The QA run has no phase: its gate is polled the same way while it is running.
  const polling =
    workflow !== null &&
    (ACTIVE_WORKFLOW_STATUSES.has(workflow.status) || workflow.qa_status === "running");
  useEffect(() => {
    if (!polling) return;
    const timer = setInterval(() => void refresh(), 3000);
    return () => clearInterval(timer);
  }, [polling, refresh]);

  const isApproved = useCallback(
    (name: SpecPhaseName) =>
      workflow?.phases.find((phase) => phase.phase === name)?.status === "approved",
    [workflow],
  );
  const canRun = (name: SpecPhaseName) =>
    PREREQUISITES[name].every(isApproved) && busyPhase === null && !retryWaiting;

  async function act(
    name: SpecPhaseName,
    action: () => Promise<unknown>,
    failure: string,
    options: { show?: boolean | SpecPhaseName; retry?: boolean } = {},
  ) {
    setBusyPhase(name);
    setActionError(null);
    try {
      await action();
      await refresh();
      if (options.show) onShowPhase(options.show === true ? name : options.show);
    } catch (error) {
      if (!(options.retry && armRetry(error))) {
        setActionError(error instanceof ApiError ? error.message : failure);
      }
    } finally {
      setBusyPhase(null);
    }
  }

  const id = workflowId ?? "";
  return {
    workflow,
    setWorkflow,
    refresh,
    busyPhase,
    actionError,
    retryNotice,
    isApproved,
    canRun,
    run: (name: SpecPhaseName) =>
      act(name, () => runSpecPhase(workspaceId, id, name), "Failed to run phase", {
        show: true,
        retry: true,
      }),
    approve: (name: SpecPhaseName) =>
      // After an approval the next phase is shown, with its Run button: the next step.
      act(name, () => approveSpecPhase(workspaceId, id, name), "Failed to approve", {
        show: PHASE_ORDER[PHASE_ORDER.indexOf(name) + 1] ?? false,
      }),
    stop: (name: SpecPhaseName) =>
      act(name, () => stopSpecPhase(workspaceId, id, name), "Failed to stop the phase"),
    requestChanges: (name: SpecPhaseName, notes: string) =>
      act(
        name,
        () => requestSpecChanges(workspaceId, id, name, notes),
        "Failed to request changes",
        { show: true, retry: true },
      ),
    submitAnswers: (answers: { id: string; answer: string }[]) =>
      act(
        "analyze",
        () => submitAnalyzeAnswers(workspaceId, id, answers),
        "Failed to submit answers",
        { show: true, retry: true },
      ),
  };
}

export type WorkflowApi = ReturnType<typeof useWorkflow>;
