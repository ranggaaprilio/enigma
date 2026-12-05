import { useEffect, useState } from "react";

import { ApiError, updateWorkspace, type WorkspaceResponse } from "../../lib/api";

/** Workspace toggle for the reviewer step (Plan 12 C5); saved as soon as it changes. */
export function ReviewGateSetting({
  workspace,
  onWorkspaceChanged,
}: {
  workspace: WorkspaceResponse;
  onWorkspaceChanged: (workspace: WorkspaceResponse) => void;
}) {
  const saved = workspace.review_before_gate ?? false;
  const [enabled, setEnabled] = useState(saved);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setEnabled(saved);
  }, [saved]);

  async function handleChange(next: boolean) {
    setEnabled(next);
    setBusy(true);
    setError(null);
    try {
      const updated = await updateWorkspace(workspace.id, { review_before_gate: next });
      setEnabled(updated.review_before_gate ?? false);
      onWorkspaceChanged(updated);
    } catch (caughtError) {
      setEnabled(!next);
      setError(caughtError instanceof ApiError ? caughtError.message : "Unable to save setting.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="rounded-md border border-line bg-white p-5">
      <label className="flex items-center gap-2 text-sm font-semibold">
        <input
          type="checkbox"
          checked={enabled}
          disabled={busy}
          onChange={(event) => void handleChange(event.target.checked)}
        />
        Review each change before the gate
      </label>
      <p className="mt-2 text-xs text-ink/60">
        After a verification's tests and observation, the reviewer role reads the change and
        reports findings as evidence. A blocking finding is sent back to be fixed while the run
        has fix attempts left. This uses one more agent run per verification round.
      </p>
      {error && <p className="mt-2 text-xs text-danger">{error}</p>}
    </div>
  );
}
