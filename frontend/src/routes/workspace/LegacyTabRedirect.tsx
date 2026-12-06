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

/** Plan 14 E3: the Floor is the workspace's own page; `…/floor?session=…` lands there. */
export function FloorRedirect() {
  const location = useLocation();
  return <Navigate to={{ pathname: "..", search: location.search }} relative="path" replace />;
}
