import { useCallback, useEffect, useMemo, useState } from "react";

import {
  listAgentRuns,
  listSpecWorkflows,
  type AgentRunResponse,
  type SpecWorkflowResponse,
} from "../../lib/api";
import { buildWorkItems } from "../../lib/workItems";
import { useSessions } from "../AgentTab/useSessions";

/** While something works the list is re-read often; otherwise slowly (a teammate's work). */
const BUSY_POLL_MS = 5_000;
const IDLE_POLL_MS = 30_000;
const SETUP_RUNS = 20;
const RECENT_RUNS = 50;

/**
 * Plan 14 E4: the workspace's work items. Conversations come from `useSessions` (paged, with
 * create/rename/delete); workflows, setup runs and the recent developer runs (a conversation's
 * status) are re-read on a poll.
 */
export function useWorkItems(workspaceId: string) {
  const sessionsApi = useSessions(workspaceId);
  const [workflows, setWorkflows] = useState<SpecWorkflowResponse[]>([]);
  const [setupRuns, setSetupRuns] = useState<AgentRunResponse[]>([]);
  const [recentRuns, setRecentRuns] = useState<AgentRunResponse[]>([]);
  const [listsLoaded, setListsLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    const [flows, setup, recent] = await Promise.allSettled([
      listSpecWorkflows(workspaceId),
      listAgentRuns(workspaceId, undefined, SETUP_RUNS, 0, "devops"),
      listAgentRuns(workspaceId, undefined, RECENT_RUNS, 0, "developer"),
    ]);
    if (flows.status === "fulfilled") setWorkflows(flows.value);
    if (setup.status === "fulfilled") setSetupRuns(setup.value);
    if (recent.status === "fulfilled") setRecentRuns(recent.value);
    setError(
      flows.status === "rejected" || setup.status === "rejected"
        ? "Some of the work could not be loaded. Trying again."
        : null,
    );
    setListsLoaded(true);
  }, [workspaceId]);

  useEffect(() => {
    setWorkflows([]);
    setSetupRuns([]);
    setRecentRuns([]);
    setListsLoaded(false);
    void reload();
  }, [reload]);

  const items = useMemo(
    () => buildWorkItems({ sessions: sessionsApi.sessions, workflows, setupRuns, recentRuns }),
    [sessionsApi.sessions, workflows, setupRuns, recentRuns],
  );
  const busy = items.some((item) => item.status === "working");

  useEffect(() => {
    if (!listsLoaded) return;
    const timer = window.setTimeout(() => void reload(), busy ? BUSY_POLL_MS : IDLE_POLL_MS);
    return () => window.clearTimeout(timer);
    // `items` re-arms the timer after every read.
  }, [listsLoaded, busy, items, reload]);

  /** A workflow the page created or changed: shown at once, without waiting for the poll. */
  const upsertWorkflow = useCallback((workflow: SpecWorkflowResponse) => {
    setWorkflows((current) =>
      current.some((item) => item.id === workflow.id)
        ? current.map((item) => (item.id === workflow.id ? workflow : item))
        : [workflow, ...current],
    );
  }, []);

  return {
    items,
    workflows,
    recentRuns,
    loaded: sessionsApi.loaded && listsLoaded,
    error: error ?? sessionsApi.error,
    sessionsApi,
    upsertWorkflow,
    reload,
  };
}
