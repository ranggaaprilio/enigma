import type { ReactNode } from "react";
import { Link, useInRouterContext } from "react-router";

/** A link to one agent run in the Agent tab (`?run=<id>`). `agentsPath` is relative to the
 * current URL: `../agents` from a sibling tab, `agents` from the workspace overview. Renders
 * nothing outside a router. */
export function AgentRunLink({
  runId,
  agentsPath = "../agents",
  children,
}: {
  runId: string;
  agentsPath?: string;
  children: ReactNode;
}) {
  const inRouter = useInRouterContext();
  if (!inRouter) return null;
  return (
    <Link
      to={`${agentsPath}?run=${encodeURIComponent(runId)}`}
      relative="path"
      className="text-primary underline"
    >
      {children}
    </Link>
  );
}
