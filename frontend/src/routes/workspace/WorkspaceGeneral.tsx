import { type FormEvent, useEffect, useState } from "react";

import { useAuth } from "../../auth/context";
import { EnvVarEditor } from "../../components/EnvVarEditor";
import { SetupEnvironmentAction } from "../../components/SetupEnvironmentAction";
import { AppRootSetting } from "../../components/workspace/AppRootSetting";
import { AutoVerifySetting } from "../../components/workspace/AutoVerifySetting";
import { QaGateSetting } from "../../components/workspace/QaGateSetting";
import { ReviewGateSetting } from "../../components/workspace/ReviewGateSetting";
import { TextInput } from "../../components/ui/TextInput";
import { BudgetConfig } from "../../components/usage/BudgetConfig";
import { runtimeLabel } from "../../lib/runtime";
import {
  ApiError,
  getWorkspaceStatus,
  reprovisionWorkspace,
  updateWorkspace,
  type WorkspaceEnvVarResponse,
  type WorkspaceResponse,
} from "../../lib/api";
import { ErrorState } from "./states";

export function WorkspaceBudget({ workspace }: { workspace: WorkspaceResponse }) {
  const { user } = useAuth();
  const canManage = user?.id === workspace.owner_id;
  return (
    <div className="mt-4">
      <BudgetConfig scope="workspace" scopeId={workspace.id} canManage={canManage} />
    </div>
  );
}

function sourceLabel(workspace: WorkspaceResponse): string {
  if (workspace.source === "template") return "template";
  if (workspace.source === "blank") return "blank";
  return "repository";
}

/** Status, branch, source, slug and where the sandbox lives: read-only facts. */
export function WorkspaceSummary({ workspace }: { workspace: WorkspaceResponse }) {
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-4">
        <Metric label="Status" value={workspace.status} />
        <Metric label="Branch" value={workspace.default_branch} />
        <Metric label="Source" value={sourceLabel(workspace)} />
        <Metric label="Slug" value={workspace.slug} />
      </div>

      <div className="rounded-md border border-line bg-white p-4">
        <p className="text-sm text-ink/60">{runtimeLabel(workspace.runtime)} runtime</p>
        <p className="mt-2 break-all font-mono text-sm">
          {workspace.sandbox_id ?? "Provisioning"} at {workspace.workspace_path}
        </p>
      </div>
    </div>
  );
}

/** "Set up environment". `agentsPath` is the Agent page relative to the page it renders on. */
export function EnvironmentCard({
  workspace,
  agentsPath,
}: {
  workspace: WorkspaceResponse;
  agentsPath: string;
}) {
  return (
    <div className="rounded-md border border-line bg-white p-4">
      <p className="text-sm font-semibold">Environment</p>
      <p className="mb-3 mt-1 text-sm text-ink/60">
        Let the agent install what the repository needs and propose its install, dev and test
        commands. Enigma then runs them, and the owner approves the result in Verify.
      </p>
      <SetupEnvironmentAction workspaceId={workspace.id} agentsPath={agentsPath} />
    </div>
  );
}

/** Settings › General: the workspace's metadata and the options that shape the loop. */
export function WorkspaceGeneralSettings({
  workspace,
  onWorkspaceChanged,
}: {
  workspace: WorkspaceResponse;
  onWorkspaceChanged: (workspace: WorkspaceResponse) => void;
}) {
  return (
    <section className="grid gap-4">
      <WorkspaceSummary workspace={workspace} />
      <WorkspaceMetadataForm workspace={workspace} onWorkspaceChanged={onWorkspaceChanged} />
      <AutoVerifySetting workspace={workspace} onWorkspaceChanged={onWorkspaceChanged} />
      <QaGateSetting workspace={workspace} onWorkspaceChanged={onWorkspaceChanged} />
      <ReviewGateSetting workspace={workspace} onWorkspaceChanged={onWorkspaceChanged} />
      <AppRootSetting workspace={workspace} onWorkspaceChanged={onWorkspaceChanged} />
      <WorkspaceBudget workspace={workspace} />
    </section>
  );
}

/** Settings › Environment: let a setup run prepare the sandbox, and the workspace's env vars. */
export function WorkspaceEnvironmentSettings({
  workspace,
  envVars,
  onWorkspaceChanged,
  onEnvVarsChanged,
}: {
  workspace: WorkspaceResponse;
  envVars: WorkspaceEnvVarResponse[];
  onWorkspaceChanged: (workspace: WorkspaceResponse) => void;
  onEnvVarsChanged: (envVars: WorkspaceEnvVarResponse[]) => void;
}) {
  return (
    <section className="grid gap-4">
      <EnvironmentCard workspace={workspace} agentsPath="../agents" />
      <EnvVarEditor
        workspace={workspace}
        envVars={envVars}
        onEnvVarsChanged={onEnvVarsChanged}
        onWorkspaceChanged={onWorkspaceChanged}
      />
    </section>
  );
}

function WorkspaceMetadataForm({
  workspace,
  onWorkspaceChanged,
}: {
  workspace: WorkspaceResponse;
  onWorkspaceChanged: (workspace: WorkspaceResponse) => void;
}) {
  const [name, setName] = useState(workspace.name);
  const [repoUrl, setRepoUrl] = useState(workspace.repo_url ?? "");
  const [defaultBranch, setDefaultBranch] = useState(workspace.default_branch);
  const [snapshot, setSnapshot] = useState(workspace.snapshot ?? "");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isChecking, setIsChecking] = useState(false);

  useEffect(() => {
    setName(workspace.name);
    setRepoUrl(workspace.repo_url ?? "");
    setDefaultBranch(workspace.default_branch);
    setSnapshot(workspace.snapshot ?? "");
  }, [workspace]);

  /**
   * Re-check the sandbox after a save so the page reflects reality instead of the status the
   * row was left with. A workspace with no sandbox (a create that failed at the runtime step)
   * cannot be recovered by a status read — there is nothing to query — so it is re-provisioned
   * instead. That is idempotent, and saving corrected settings is the moment the retry is
   * most likely to succeed.
   */
  async function refreshSandbox(saved: WorkspaceResponse) {
    setIsChecking(true);
    try {
      if (saved.status === "error" || !saved.sandbox_id) {
        const provisioned = await reprovisionWorkspace(saved.id);
        onWorkspaceChanged(provisioned);
        setMessage(`Workspace settings saved. Sandbox is ${provisioned.status}.`);
      } else {
        const checked = await getWorkspaceStatus(saved.id);
        onWorkspaceChanged({ ...saved, ...checked });
        setMessage(`Workspace settings saved. Sandbox is ${checked.status}.`);
      }
    } catch (caughtError) {
      setError(
        `Settings saved, but the sandbox is still unavailable: ${
          caughtError instanceof ApiError ? caughtError.message : "check failed"
        }`,
      );
    } finally {
      setIsChecking(false);
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setMessage(null);
    setIsSubmitting(true);

    let updated: WorkspaceResponse;
    try {
      // Blank/template workspaces have no remote; sending "" would be rejected, so omit it.
      updated = await updateWorkspace(workspace.id, {
        name,
        default_branch: defaultBranch,
        snapshot: snapshot.trim() || null,
        ...(repoUrl.trim() ? { repo_url: repoUrl.trim() } : {}),
      });
    } catch (caughtError) {
      setError(caughtError instanceof ApiError ? caughtError.message : "Unable to save workspace.");
      return;
    } finally {
      setIsSubmitting(false);
    }

    onWorkspaceChanged(updated);
    setMessage("Workspace settings saved.");
    await refreshSandbox(updated);
  }

  return (
    <form className="rounded-md border border-line bg-white p-5 shadow-soft" onSubmit={handleSubmit}>
      <h3 className="text-base font-semibold">Workspace settings</h3>
      <div className="mt-4 grid gap-4 md:grid-cols-2">
        <TextInput label="Workspace name" value={name} onChange={setName} />
        <TextInput label="Default branch" value={defaultBranch} onChange={setDefaultBranch} />
      </div>
      <div className="mt-4">
        <TextInput
          label="Repository URL (optional)"
          value={repoUrl}
          onChange={setRepoUrl}
          hint="Connecting credentials from Code › Repository also sets this."
        />
      </div>
      {/* A snapshot only means something on Daytona; OpenSandbox runs OPENSANDBOX_SANDBOX_IMAGE. */}
      {workspace.runtime === "daytona" && (
        <div className="mt-4">
          <TextInput
            label="Daytona snapshot"
            value={snapshot}
            onChange={setSnapshot}
          />
        </div>
      )}

      {message && (
        <div className="mt-4 rounded-md border border-signal/30 bg-[#f0faf5] px-3 py-2 text-sm text-signal">
          {message}
        </div>
      )}
      {error && (
        <div className="mt-4">
          <ErrorState message={error} />
        </div>
      )}

      <button
        className="mt-4 rounded-md bg-primary px-4 py-2 font-semibold text-white transition hover:bg-primary-active disabled:cursor-not-allowed disabled:bg-primary/45"
        type="submit"
        disabled={isSubmitting || isChecking}
      >
        {isSubmitting ? "Saving..." : isChecking ? "Checking sandbox..." : "Save settings"}
      </button>
    </form>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-md border border-line bg-white p-4">
      <p className="text-sm text-ink/60">{label}</p>
      <p className="mt-2 break-words text-xl font-semibold capitalize">{value}</p>
    </div>
  );
}
