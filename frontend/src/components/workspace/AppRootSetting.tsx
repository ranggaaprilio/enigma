import { type FormEvent, useEffect, useState } from "react";
import { FolderTree } from "lucide-react";

import { ApiError, updateWorkspace, type WorkspaceResponse } from "../../lib/api";
import { usePermissions } from "../../auth/permissions";

/** Where in the repository this workspace works: commands, the dev server and the terminal all
 * start there. Matters for a monorepo whose app sits in a subfolder. */
export function AppRootSetting({
  workspace,
  onWorkspaceChanged,
}: {
  workspace: WorkspaceResponse;
  onWorkspaceChanged: (workspace: WorkspaceResponse) => void;
}) {
  const { can } = usePermissions();
  const canManage = can("command.manage");
  const saved = workspace.app_root ?? "";
  const [draft, setDraft] = useState(saved);
  const [busy, setBusy] = useState(false);
  const [justSaved, setJustSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setDraft(saved);
  }, [saved]);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setJustSaved(false);
    try {
      const updated = await updateWorkspace(workspace.id, { app_root: draft.trim() });
      setDraft(updated.app_root ?? "");
      setJustSaved(true);
      onWorkspaceChanged(updated);
    } catch (caughtError) {
      setError(
        caughtError instanceof ApiError ? caughtError.message : "Unable to save the app root.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="rounded-md border border-line bg-white p-5">
      <div className="flex items-center gap-2">
        <FolderTree className="h-4 w-4 text-ink/55" aria-hidden="true" />
        <h4 className="text-sm font-semibold">App root</h4>
      </div>
      <p className="mt-2 text-xs text-ink/60">
        The directory inside the repository this workspace works in. Commands, the dev server
        and the terminal all start here. Leave empty for the repository root.
      </p>
      <form className="mt-3 flex flex-wrap items-center gap-2" onSubmit={handleSubmit}>
        <input
          aria-label="App root"
          className="min-w-0 flex-1 rounded-md border border-line bg-white px-3 py-2 font-mono text-sm outline-none transition focus:border-ink"
          placeholder="apps/api"
          value={draft}
          disabled={!canManage}
          onChange={(event) => {
            setDraft(event.target.value);
            setJustSaved(false);
          }}
        />
        <button
          className="rounded-md border border-line bg-white px-4 py-2 text-sm font-semibold transition hover:bg-panel disabled:cursor-not-allowed disabled:opacity-50"
          type="submit"
          disabled={!canManage || busy || draft.trim() === saved}
        >
          {busy ? "Saving..." : "Save"}
        </button>
        {justSaved && <span className="text-sm text-signal">Saved</span>}
      </form>
      {error && (
        <p role="alert" className="mt-2 text-xs text-danger">
          {error}
        </p>
      )}
    </div>
  );
}
