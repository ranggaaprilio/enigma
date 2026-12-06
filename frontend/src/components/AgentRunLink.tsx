import type { ReactNode } from "react";
import { Link, useInRouterContext } from "react-router";

import { useWorkspaceHref } from "../lib/workspacePath";

/** A link to one agent run: the workspace's Floor page with `?run=<id>` (Plan 14 E4; the Agent
 * page is gone), right from any depth. The page shows the run in its detail panel, with its
 * conversation or workflow when it has one. Renders nothing outside a router. */
export function AgentRunLink({ runId, children }: { runId: string; children: ReactNode }) {
  const inRouter = useInRouterContext();
  const href = useWorkspaceHref();
  if (!inRouter) return null;
  return (
    <Link
      to={href(`?run=${encodeURIComponent(runId)}`)}
      relative="path"
      className="text-primary underline"
    >
      {children}
    </Link>
  );
}
