import { useEffect, useState } from "react";
import { Link } from "react-router";

import { AppShell } from "../components/AppShell";
import { listWorkspaces, type WorkspaceResponse } from "../lib/api";

/**
 * Plan 13 D4: a signed-in user nobody has added to a team yet. Registration is open, so a new
 * account gets no access of its own; the owner (or a team lead) adds people from the team's
 * Members page.
 */
export function NoTeamRoute() {
  const [personal, setPersonal] = useState<WorkspaceResponse[]>([]);

  useEffect(() => {
    const controller = new AbortController();
    listWorkspaces(controller.signal)
      .then((workspaces) => setPersonal(workspaces.filter((workspace) => !workspace.team_id)))
      .catch(() => setPersonal([]));
    return () => controller.abort();
  }, []);

  return (
    <AppShell>
      <main className="mx-auto w-full max-w-2xl px-6 py-16">
        <h1 className="text-2xl font-semibold text-ink">You are not on a team yet</h1>
        <p className="mt-3 text-sm text-body">
          Ask the owner of this Enigma installation to add you to the team. They can do it from
          the team&apos;s Members page with the email you signed up with.
        </p>
        {personal.length > 0 && (
          <section className="mt-8 rounded-xl border border-line bg-panel p-5">
            <p className="text-sm font-semibold text-ink">Your personal workspace</p>
            <ul className="mt-2 space-y-1 text-sm">
              {personal.map((workspace) => (
                <li key={workspace.id}>
                  <Link className="text-primary hover:underline" to={`/workspaces/${workspace.id}`}>
                    {workspace.name}
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        )}
      </main>
    </AppShell>
  );
}
