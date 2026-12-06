import { Navigate, useLocation } from "react-router";

/**
 * Plan 14 E2: an old workspace URL (`…/repository`, `…/commands`, …) lands on the tab that now
 * holds its page. The rest of the query is carried over, so a bookmarked or shared link keeps
 * working.
 */
export function LegacyTabRedirect({ to, tab }: { to: string; tab: string }) {
  const location = useLocation();
  const params = new URLSearchParams(location.search);
  params.set("tab", tab);
  return <Navigate to={{ pathname: `../${to}`, search: `?${params}` }} relative="path" replace />;
}

/**
 * Plan 14 E5: Verify is not a page any more. `…/verify?run=<id>` lands on the Floor with
 * `?verification=<id>` on the Evidence tab, and the Floor finds the work the run judges.
 */
export function VerifyRedirect() {
  const location = useLocation();
  const params = new URLSearchParams(location.search);
  const run = params.get("run");
  params.delete("run");
  if (run) {
    params.set("verification", run);
    params.set("detail", "evidence");
  }
  const search = params.toString();
  return <Navigate to={{ pathname: "..", search: search ? `?${search}` : "" }} relative="path" replace />;
}

/** Plan 14 E3: the Floor is the workspace's own page; `…/floor?session=…` lands there. */
export function FloorRedirect() {
  const location = useLocation();
  return <Navigate to={{ pathname: "..", search: location.search }} relative="path" replace />;
}
