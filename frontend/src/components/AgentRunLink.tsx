import type { ReactNode } from "react";
import { Link, useInRouterContext } from "react-router";

import { useWorkspaceHref } from "../lib/workspacePath";

/** A link to one agent run in the Agent tab (`?run=<id>`). Without `agentsPath` it is the
 * workspace's Agent page (Plan 14 E3: right from any depth); `agentsPath` overrides it, relative
 * to the current URL. Renders nothing outside a router. */
export function AgentRunLink({
  runId,
  agentsPath,
  children,
}: {
  runId: string;
  agentsPath?: string;
  children: ReactNode;
}) {
  const inRouter = useInRouterContext();
  const href = useWorkspaceHref();
  if (!inRouter) return null;
  return (
    <Link
      to={`${agentsPath ?? href("agents")}?run=${encodeURIComponent(runId)}`}
      relative="path"
      className="text-primary underline"
    >
      {children}
    </Link>
  );
}
