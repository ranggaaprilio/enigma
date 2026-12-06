import { createContext, useCallback, useContext } from "react";

/**
 * Plan 14 E3: the workspace's own URL (`/workspaces/<id>` or the team form), provided by the
 * workspace layout. Pages sit at different depths (the Floor is the index route, Verify is a
 * child), so a link to another workspace page cannot be written as one relative path.
 */
export const WorkspacePathContext = createContext<string | null>(null);

/**
 * `href("verify?run=…")` → the page under the workspace. Outside the workspace layout (a
 * component rendered on its own in a test) it falls back to a sibling page, `../verify?run=…`,
 * which is what these links were before; use it with `relative="path"`.
 */
export function useWorkspaceHref(): (page: string) => string {
  const base = useContext(WorkspacePathContext);
  return useCallback(
    (page: string) => {
      if (base === null) return page.startsWith("?") ? `..${page}` : `../${page}`;
      if (page === "" || page.startsWith("?")) return `${base}${page}`;
      return `${base}/${page}`;
    },
    [base],
  );
}
