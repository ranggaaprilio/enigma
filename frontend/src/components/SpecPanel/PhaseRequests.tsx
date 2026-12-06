import { useEffect, useState } from "react";
import { Link, useInRouterContext } from "react-router";

import { listAgentRequests, type AgentRequestResponse } from "../../lib/api";
import { useWorkspaceHref } from "../../lib/workspacePath";
import { AgentRunLink } from "../AgentRunLink";
import { cut, plain } from "../FloorPanel/floorModel";
import { InfoTip } from "../ui/InfoTip";

const TEXT_MAX = 300;
const POLL_MS = 5000;

/** "12,345 tokens · $0.0234", or null when nothing is known yet. */
export function formatPhaseTotals(
  tokens: number | null | undefined,
  cost: number | null | undefined,
): string | null {
  if (tokens == null && cost == null) return null;
  const parts: string[] = [];
  if (tokens != null) parts.push(`${tokens.toLocaleString("en-US")} tokens`);
  if (cost != null) parts.push(`$${cost.toFixed(4)}`);
  return parts.join(" · ");
}

/**
 * Plan 12 C8: the requests the implement run's conversation left, so a person sees at the gate
 * what was asked and how it ended. `need` and `result` are agent text: rendered as text only,
 * cleaned and cut. Polls while `live` (the phase is running).
 */
export function PhaseRequests({
  workspaceId,
  sessionId,
  refreshKey,
  live = false,
}: {
  workspaceId: string;
  sessionId: string;
  refreshKey?: string;
  live?: boolean;
}) {
  const [requests, setRequests] = useState<AgentRequestResponse[]>([]);
  const inRouter = useInRouterContext();
  const href = useWorkspaceHref();

  useEffect(() => {
    const controller = new AbortController();
    const load = () => {
      listAgentRequests(workspaceId, sessionId, controller.signal)
        .then((rows) => {
          if (!controller.signal.aborted) setRequests(rows);
        })
        .catch(() => {
          // The list is a view of the gate, never a blocker: keep what was shown.
        });
    };
    load();
    const timer = live ? setInterval(load, POLL_MS) : undefined;
    return () => {
      controller.abort();
      if (timer) clearInterval(timer);
    };
  }, [workspaceId, sessionId, refreshKey, live]);

  if (requests.length === 0) return null;
  return (
    <div className="mt-4 rounded-md border border-line p-4" data-testid="spec-phase-requests">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="flex items-center gap-1 text-sm font-semibold text-ink">
          Requests to other roles <InfoTip term="Request" />
        </h4>
        {inRouter && (
          <Link
            // Plan 14 E3: the Floor is the workspace's own page.
            to={href(`?session=${encodeURIComponent(sessionId)}`)}
            relative="path"
            className="text-xs text-primary underline"
          >
            Watch on the floor
          </Link>
        )}
      </div>
      <ul className="mt-3 flex flex-col gap-3">
        {requests.map((item) => (
          <li key={item.id} className="rounded-md border border-line bg-white p-3 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded-full bg-panel px-2 py-0.5 text-xs text-ink">
                {item.to_role}
              </span>
              <span className="text-xs text-muted">{item.status}</span>
              {item.handler_run_id && (
                <span className="text-xs">
                  <AgentRunLink runId={item.handler_run_id}>Open its run</AgentRunLink>
                </span>
              )}
            </div>
            <p className="mt-2 whitespace-pre-wrap break-words text-body">
              {cut(plain(item.need), TEXT_MAX)}
            </p>
            {item.result && (
              <p className="mt-1 whitespace-pre-wrap break-words text-xs text-muted">
                {cut(plain(item.result), TEXT_MAX)}
              </p>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
