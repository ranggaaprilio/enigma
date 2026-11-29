import { createContext, useContext } from "react";

import type { HomeResponse } from "../lib/api";

/**
 * Plan 13 D4: how much of the Project -> Team hierarchy this user needs to see.
 *
 * `loading` while `/home` is in flight; `failed` when it could not be read, which behaves like
 * `multi` (today's screens) so an outage never hides anything. The backend stays the only
 * authority on access; this only decides which screens to skip.
 */
export type HomeState =
  | { mode: "loading" }
  | { mode: "failed" }
  | { mode: "none" }
  | { mode: "multi" }
  | {
      mode: "single";
      projectId: string;
      projectName: string;
      teamId: string;
      teamName: string;
    };

export function homeFromResponse(response: HomeResponse): HomeState {
  if (response.mode === "single" && response.project_id && response.team_id) {
    return {
      mode: "single",
      projectId: response.project_id,
      projectName: response.project_name ?? "",
      teamId: response.team_id,
      teamName: response.team_name ?? "",
    };
  }
  return { mode: response.mode === "none" ? "none" : "multi" };
}

export function singleTeamPath(home: HomeState): string | null {
  return home.mode === "single" ? `/projects/${home.projectId}/teams/${home.teamId}` : null;
}

export type HomeValue = { home: HomeState; refresh: () => Promise<void> };

export const HomeContext = createContext<HomeValue | null>(null);

/** Does not throw without a provider (component tests render pieces standalone): `failed`. */
export function useHome(): HomeValue {
  return useContext(HomeContext) ?? { home: { mode: "failed" }, refresh: async () => undefined };
}
