import { useEffect, useState } from "react";

import { ApiError, updateWorkspace, type WorkspaceResponse } from "../../lib/api";

/** Workspace toggle for the Spec Kit QA gate (Plan 12 C4b); saved as soon as it changes. */
export function QaGateSetting({
  workspace,
  onWorkspaceChanged,
}: {
  workspace: WorkspaceResponse;
  onWorkspaceChanged: (workspace: WorkspaceResponse) => void;
}) {
  const saved = workspace.qa_before_implement ?? false;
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
      const updated = await updateWorkspace(workspace.id, { qa_before_implement: next });
      setEnabled(updated.qa_before_implement ?? false);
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
        QA probes before Spec Kit implement
      </label>
      <p className="mt-2 text-xs text-ink/60">
        After a workflow's tasks are approved, the QA role proposes API probes from the spec. You
        approve them before implement can start, and implement is verified with them. A workflow
        that has already started implementing is not blocked.
      </p>
      {error && <p className="mt-2 text-xs text-danger">{error}</p>}
    </div>
  );
}
