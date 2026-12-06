import { useCallback, useEffect, useState } from "react";
import { AlertCircle, CircleDot, RefreshCw, Square, WifiOff } from "lucide-react";
import { Link, useInRouterContext } from "react-router";

import {
  getAgentRun,
  stopAgentRun,
  type AgentRunDetailResponse,
  type AgentRunStatus,
} from "../../lib/api";
import { useAgentRunStream } from "../../lib/useAgentRunStream";
import { useWorkspaceHref } from "../../lib/workspacePath";
import { usePermissions } from "../../auth/permissions";
import { Notice } from "./Notice";
import { TurnView } from "./TurnView";

/** One agent run on its own: its status and tool calls, live while it is working. This is how
 * a run without a session (a setup run) is followed; there is no composer, a run is one turn. */
export function RunView({
  workspaceId,
  runId,
  onFinished,
}: {
  workspaceId: string;
  runId: string;
  /** Called when the run reaches a terminal status while it is being watched. */
  onFinished?: () => void;
}) {
  const { can } = usePermissions();
  const inRouter = useInRouterContext();
  const href = useWorkspaceHref();
  const [run, setRun] = useState<AgentRunDetailResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getAgentRun(workspaceId, runId)
      .then((value) => {
        if (!cancelled) setRun(value);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load run");
      });
    return () => {
      cancelled = true;
    };
  }, [workspaceId, runId]);

  const active = run !== null && (run.status === "thinking" || run.status === "executing");

  const handleTerminal = useCallback(
    (status: AgentRunStatus) => {
      // The run finished: show its persisted status and events. The stream is closed by now,
      // so if the reload fails the status it reported is all there is: never leave the run
      // looking active.
      getAgentRun(workspaceId, runId)
        .then(setRun)
        .catch(() => setRun((current) => (current ? { ...current, status } : current)));
      onFinished?.();
    },
    [workspaceId, runId, onFinished],
  );

  const { events, connectionState, agentError } = useAgentRunStream(workspaceId, runId, {
    enabled: active,
    onTerminal: handleTerminal,
  });

  const isSetup = run?.role === "devops";

  return (
    <div className="flex min-h-0 min-w-0 flex-col">
      <header className="flex min-h-16 shrink-0 items-center justify-between gap-4 border-b border-line px-5 py-3">
        <div className="min-w-0">
          <h3 className="truncate text-base font-semibold text-ink">
            {isSetup ? "Setup run" : "Agent run"}
          </h3>
          <p className="mt-0.5 text-xs text-muted">
            {isSetup
              ? "The agent prepares the environment and proposes the workspace's commands."
              : "A single agent run."}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {run && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-panel px-2.5 py-1 text-xs font-medium capitalize text-body">
              <CircleDot
                className={`h-3 w-3 ${active ? "animate-pulse text-primary" : "text-muted"}`}
                aria-hidden="true"
              />
              {run.status}
            </span>
          )}
          {active && can("agent.run") && (
            <button
              type="button"
              // The terminal stream frame reconciles the status.
              onClick={() => void stopAgentRun(workspaceId, runId).catch(() => undefined)}
              className="flex items-center gap-1.5 rounded-lg border border-line bg-white px-3 py-1.5 text-sm font-semibold text-ink transition hover:bg-panel"
            >
              <Square className="h-4 w-4" aria-hidden="true" />
              Stop
            </button>
          )}
        </div>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto bg-canvas px-4 py-6 sm:px-6">
        <div className="mx-auto flex w-full max-w-3xl flex-col gap-5">
          {active && connectionState === "reconnecting" && (
            <Notice tone="warn">
              <RefreshCw className="h-4 w-4 animate-spin" />
              Reconnecting…
            </Notice>
          )}
          {active && connectionState === "disconnected" && (
            <Notice tone="danger">
              <WifiOff className="h-4 w-4" />
              Live stream disconnected. The agent may still be running — reload to reconnect.
            </Notice>
          )}
          {error && (
            <Notice tone="danger">
              <AlertCircle className="h-4 w-4" />
              {error}
            </Notice>
          )}
          {!run && !error && <p className="text-sm text-muted">Loading run…</p>}
          {run && (
            <TurnView
              turn={run}
              workspaceId={workspaceId}
              isActive={active}
              events={active ? events : run.events}
              agentError={active ? agentError : null}
            />
          )}
          {isSetup && run?.status === "completed" && (
            <Notice tone="neutral">
              <span>
                Enigma now runs the proposed commands. The proof and its approval are in the{" "}
                {inRouter ? (
                  <Link
                    to={href(`?run=${encodeURIComponent(runId)}&detail=evidence`)}
                    relative="path"
                    className="text-primary underline"
                  >
                    Evidence tab
                  </Link>
                ) : (
                  "Evidence tab"
                )}
                .
              </span>
            </Notice>
          )}
        </div>
      </div>
    </div>
  );
}
