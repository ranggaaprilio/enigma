import { useCallback, useEffect, useMemo, useState } from "react";

import {
  getReviewQueue,
  listVerificationRuns,
  type AgentRunResponse,
  type ReviewQueueItem,
  type SpecWorkflowResponse,
  type VerificationRunResponse,
} from "../../lib/api";
import { buildGates } from "../../lib/workGates";

const POLL_MS = 15_000;
/** The API's own cap: older runs are found by id when a link names one. */
const RUNS_LIMIT = 100;

/**
 * Plan 14 E5: this workspace's gates waiting for the caller (the review queue, scoped by the
 * server to what the caller may decide) and its verification runs, re-read on a poll. A caller
 * who cannot drive the workspace never asks for the runs (the route would refuse).
 */
export function useWorkGates({
  workspaceId,
  canDrive,
  workflows,
  recentRuns,
}: {
  workspaceId: string;
  canDrive: boolean;
  workflows: SpecWorkflowResponse[];
  recentRuns: AgentRunResponse[];
}) {
  const [queue, setQueue] = useState<ReviewQueueItem[]>([]);
  const [runs, setRuns] = useState<VerificationRunResponse[]>([]);
  /** Bumped after every read, so a view of the runs can re-read its own list. */
  const [version, setVersion] = useState(0);

  const reload = useCallback(async () => {
    const [queued, listed] = await Promise.allSettled([
      getReviewQueue(),
      canDrive ? listVerificationRuns(workspaceId, RUNS_LIMIT) : Promise.resolve([]),
    ]);
    if (queued.status === "fulfilled") setQueue(queued.value.items);
    if (listed.status === "fulfilled") setRuns(listed.value);
    setVersion((value) => value + 1);
  }, [workspaceId, canDrive]);

  useEffect(() => {
    setQueue([]);
    setRuns([]);
    void reload();
    const timer = window.setInterval(() => void reload(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [reload]);

  const gates = useMemo(() => {
    const sessionOfRun = new Map<string, string>();
    for (const run of recentRuns) if (run.session_id) sessionOfRun.set(run.id, run.session_id);
    return buildGates(queue, workspaceId, runs, { workflows, sessionOfRun });
  }, [queue, workspaceId, runs, workflows, recentRuns]);

  return { gates, verificationRuns: runs, version, reload };
}
