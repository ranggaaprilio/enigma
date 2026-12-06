import { type FormEvent, useCallback, useEffect, useState } from "react";

import { DiffView } from "../../components/AgentTab/DiffView";
import { WorktreesPanel } from "../../components/WorktreesPanel";
import { ConfirmModal } from "../../components/ui/ConfirmModal";
import { Spinner } from "../../components/ui/Spinner";
import { TextInput } from "../../components/ui/TextInput";
import { ProviderAuthSelector } from "../../components/workspace/ProviderAuthSelector";
import { useActiveWorktree } from "../../lib/activeWorktree";
import {
  PROVIDER_HELP,
  authTypeLabel,
  providerLabel,
  resolveProvider,
} from "../../lib/gitProviders";
import { useRepositoryCredential } from "../../lib/useRepositoryCredential";
import {
  ApiError,
  cloneRepository,
  commitRepository,
  commitWorktree,
  connectRepository,
  discardRepositoryChanges,
  fetchRepository,
  getCommitDetail,
  getRepositoryDiff,
  getRepositoryLog,
  getRepositoryStatus,
  pullRepository,
  pullWorktree,
  pushRepository,
  pushWorktree,
  setupWorkspaceEnvironment,
  type GitCommitResponse,
  type GitProviderChoice,
  type RepositoryAuthType,
  type RepositoryCommitDetailResponse,
  type RepositoryCredentialResponse,
  type RepositoryStatusResponse,
  type WorkspaceResponse,
} from "../../lib/api";
import { ErrorState, LoadingState } from "./states";

type RepositoryState =
  | { status: "loading" }
  | { status: "ready"; data: RepositoryStatusResponse }
  | { status: "error"; message: string };

function formatCommitTime(iso: string): string {
  const then = new Date(iso).getTime();
  const diffMs = Date.now() - then;
  if (Number.isNaN(diffMs)) return "";
  const seconds = Math.floor(diffMs / 1000);
  if (seconds < 60) return "just now";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days}d ago`;
  return new Date(iso).toLocaleDateString();
}

export function RepositoryView({
  workspace,
  onWorkspaceChanged,
}: {
  workspace: WorkspaceResponse;
  onWorkspaceChanged: (workspace: WorkspaceResponse) => void;
}) {
  // One credential fetch shared by both panels: the connection card shows it, the worktrees
  // panel uses it to decide whether provider-native pull requests are available.
  const { credential, refresh } = useRepositoryCredential(workspace.id, workspace.repo_url);
  return (
    <>
      <RepositoryPanel
        workspace={workspace}
        credential={credential}
        onCredentialChanged={() => void refresh()}
        onWorkspaceChanged={onWorkspaceChanged}
      />
      <WorktreesPanel workspace={workspace} credential={credential} />
    </>
  );
}

function RepositoryPanel({
  workspace,
  credential,
  onCredentialChanged,
  onWorkspaceChanged,
}: {
  workspace: WorkspaceResponse;
  credential: RepositoryCredentialResponse | null;
  onCredentialChanged: () => void;
  onWorkspaceChanged: (workspace: WorkspaceResponse) => void;
}) {
  const [repoUrl, setRepoUrl] = useState(workspace.repo_url ?? "");
  const [token, setToken] = useState("");
  const [username, setUsername] = useState("");
  const [provider, setProvider] = useState<GitProviderChoice>("auto");
  const [authType, setAuthType] = useState<RepositoryAuthType>("personal_access_token");
  const [showConnectForm, setShowConnectForm] = useState(false);
  const [copyLabel, setCopyLabel] = useState("Copy");
  const [commitMessage, setCommitMessage] = useState("");
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [diff, setDiff] = useState("");
  const [repoState, setRepoState] = useState<RepositoryState>({ status: "loading" });
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  // The Changes view follows the worktree selected in the Worktrees panel. The selection is
  // broadcast via useActiveWorktree, so picking a branch there refreshes this panel live.
  // null => the base clone.
  const [active] = useActiveWorktree(workspace.id);
  const worktreeId = active?.id;
  // The right-hand panel toggles between the working-tree diff (Changes) and commit history.
  const [rightTab, setRightTab] = useState<"changes" | "history">("changes");
  const [history, setHistory] = useState<GitCommitResponse[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [selectedCommit, setSelectedCommit] = useState<string | null>(null);
  const [commitDetail, setCommitDetail] = useState<RepositoryCommitDetailResponse | null>(null);
  // A pending discard awaiting confirmation. `path === null` means discard every change.
  const [pendingDiscard, setPendingDiscard] = useState<{ path: string | null } | null>(null);

  useEffect(() => {
    setRepoUrl(workspace.repo_url ?? "");
  }, [workspace.repo_url]);

  const loadRepositoryStatus = useCallback(
    async (signal?: AbortSignal) => {
      setRepoState({ status: "loading" });
      try {
        const data = await getRepositoryStatus(workspace.id, worktreeId, signal);
        setRepoState({ status: "ready", data });
        setSelectedPath((currentPath) => {
          if (currentPath && data.files.some((file) => file.path === currentPath)) {
            return currentPath;
          }
          return data.files[0]?.path ?? null;
        });
      } catch (caughtError) {
        if (caughtError instanceof DOMException && caughtError.name === "AbortError") {
          return;
        }
        setRepoState({
          status: "error",
          message:
            caughtError instanceof ApiError ? caughtError.message : "Unable to load repository.",
        });
      }
    },
    [workspace.id, worktreeId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadRepositoryStatus(controller.signal);
    return () => controller.abort();
  }, [loadRepositoryStatus]);

  const statusData = repoState.status === "ready" ? repoState.data : null;
  const selectedFile =
    selectedPath && statusData
      ? statusData.files.find((file) => file.path === selectedPath) ?? null
      : null;

  useEffect(() => {
    if (!selectedPath) {
      setDiff("");
      return;
    }

    const controller = new AbortController();
    getRepositoryDiff(workspace.id, selectedPath, worktreeId, controller.signal)
      .then((response) => setDiff(response.diff))
      .catch((caughtError: unknown) => {
        if (caughtError instanceof DOMException && caughtError.name === "AbortError") {
          return;
        }
        setDiff("");
        setError(caughtError instanceof ApiError ? caughtError.message : "Unable to load diff.");
      });

    return () => controller.abort();
  }, [selectedPath, workspace.id, worktreeId]);

  const loadHistory = useCallback(
    async (signal?: AbortSignal) => {
      setHistoryLoading(true);
      setHistoryError(null);
      try {
        const response = await getRepositoryLog(workspace.id, worktreeId, 50, 0, signal);
        setHistory(response.commits);
        setSelectedCommit((current) => {
          if (current && response.commits.some((commit) => commit.hash === current)) {
            return current;
          }
          return response.commits[0]?.hash ?? null;
        });
        setHistoryLoading(false);
      } catch (caughtError) {
        if (caughtError instanceof DOMException && caughtError.name === "AbortError") return;
        setHistory([]);
        setHistoryError(
          caughtError instanceof ApiError ? caughtError.message : "Unable to load history.",
        );
        setHistoryLoading(false);
      }
    },
    [workspace.id, worktreeId],
  );

  // Load history lazily — only when the History tab is active — and reload when the branch changes.
  useEffect(() => {
    if (rightTab !== "history") return;
    const controller = new AbortController();
    void loadHistory(controller.signal);
    return () => controller.abort();
  }, [rightTab, loadHistory]);

  useEffect(() => {
    if (rightTab !== "history" || !selectedCommit) {
      setCommitDetail(null);
      return;
    }
    const controller = new AbortController();
    getCommitDetail(workspace.id, selectedCommit, worktreeId, controller.signal)
      .then(setCommitDetail)
      .catch((caughtError: unknown) => {
        if (caughtError instanceof DOMException && caughtError.name === "AbortError") return;
        setCommitDetail(null);
      });
    return () => controller.abort();
  }, [rightTab, selectedCommit, workspace.id, worktreeId]);

  async function runAction(actionName: string, action: () => Promise<string>) {
    setBusyAction(actionName);
    setError(null);
    setMessage(null);
    try {
      const nextMessage = await action();
      setMessage(nextMessage);
      await loadRepositoryStatus();
    } catch (caughtError) {
      setError(caughtError instanceof ApiError ? caughtError.message : "Repository action failed.");
    } finally {
      setBusyAction(null);
    }
  }

  const resolvedProvider = resolveProvider(repoUrl, provider);
  const providerHelp = PROVIDER_HELP[resolvedProvider];
  const connectFormVisible = credential === null || showConnectForm;

  async function handleConnect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!repoUrl.trim()) {
      setError("Enter a repository URL.");
      return;
    }
    if (authType === "personal_access_token") {
      if (!token.trim()) {
        setError(`Enter your ${providerHelp.tokenLabel.toLowerCase()}.`);
        return;
      }
      if (providerHelp.requiresUsername && !username.trim()) {
        setError("Enter your username.");
        return;
      }
    }
    await runAction("connect", async () => {
      const updated = await connectRepository(workspace.id, {
        repo_url: repoUrl,
        provider,
        auth_type: authType,
        ...(authType === "personal_access_token"
          ? { token, ...(username.trim() ? { username: username.trim() } : {}) }
          : {}),
      });
      onWorkspaceChanged(updated);
      onCredentialChanged();
      setToken("");
      setShowConnectForm(false);
      return authType === "ssh_key"
        ? "Deploy key ready. Add the public key on your git host, then clone."
        : "Repository credentials saved.";
    });
  }

  async function copyPublicKey() {
    if (!credential?.public_key) return;
    await navigator.clipboard?.writeText(credential.public_key);
    setCopyLabel("Copied");
    window.setTimeout(() => setCopyLabel("Copy"), 1200);
  }

  async function handleDiscard(path: string | null) {
    await runAction("discard", async () => {
      const response = await discardRepositoryChanges(workspace.id, path ?? undefined, worktreeId);
      if (path === null || path === selectedPath) setSelectedPath(null);
      return response.message;
    });
    setPendingDiscard(null);
  }

  async function handleCommit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!commitMessage.trim()) {
      setError("Enter a commit message.");
      return;
    }
    await runAction("commit", async () => {
      // Commit to whichever worktree the Changes view is showing, so what you see is
      // what you commit. With no worktree selected this targets the base clone.
      const response = active
        ? await commitWorktree(workspace.id, active.id, { message: commitMessage })
        : await commitRepository(workspace.id, { message: commitMessage });
      setCommitMessage("");
      return response.message;
    });
  }

  return (
    <section className="mt-4 grid gap-4 xl:grid-cols-[360px_minmax(0,1fr)]">
      <div className="rounded-md border border-line bg-white p-5 shadow-soft">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="text-sm font-medium uppercase tracking-[0.16em] text-ink/55">
              Repository
            </p>
            <h3 className="mt-1 text-base font-semibold">Connection</h3>
          </div>
          <span className="rounded-full bg-white px-3 py-1 text-sm font-semibold text-ink/65">
            {statusData?.cloned
              ? statusData.branch ?? "Detached"
              : workspace.repo_url
                ? "Not cloned"
                : "No remote"}
          </span>
        </div>

        {!workspace.repo_url && credential === null && (
          <div className="mt-4 rounded-md border border-dashed border-line bg-canvas p-4 text-sm text-body">
            <p className="font-semibold text-ink">Connect a remote</p>
            <p className="mt-1">
              This workspace was {workspace.source === "template" ? "created from a template" : "started blank"}.
              Add a remote below to push, pull, and open pull requests.
            </p>
          </div>
        )}

        {credential && (
          <div className="mt-4 rounded-md border border-line bg-canvas p-4 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded-full bg-line px-2 py-0.5 text-xs font-semibold text-ink">
                {providerLabel(credential.provider)}
              </span>
              <span className="text-body">{authTypeLabel(credential.auth_type)}</span>
              {credential.username && (
                <span className="font-mono text-xs text-muted">as {credential.username}</span>
              )}
              <button
                type="button"
                onClick={() => setShowConnectForm((value) => !value)}
                className="ml-auto text-xs font-medium text-primary hover:underline"
              >
                {showConnectForm ? "Cancel" : "Change credentials"}
              </button>
            </div>
            {credential.public_key && (
              <div className="mt-3">
                <p className="text-xs text-body">{PROVIDER_HELP[credential.provider].sshHelp}</p>
                <pre className="mt-2 max-h-32 overflow-auto whitespace-pre-wrap break-all rounded-md bg-white p-2 font-mono text-xs text-ink">
                  {credential.public_key}
                </pre>
                <button
                  type="button"
                  onClick={() => void copyPublicKey()}
                  className="mt-2 rounded-md border border-line bg-white px-3 py-1 text-xs font-semibold text-ink hover:bg-panel"
                >
                  {copyLabel}
                </button>
              </div>
            )}
          </div>
        )}

        {connectFormVisible && (
          <form className="mt-4 space-y-3" onSubmit={handleConnect}>
            <TextInput
              label="Repository URL"
              value={repoUrl}
              onChange={setRepoUrl}
              placeholder={providerHelp.urlPlaceholder}
              mono
            />
            <ProviderAuthSelector
              repoUrl={repoUrl}
              provider={provider}
              onProviderChange={setProvider}
              authType={authType}
              onAuthTypeChange={setAuthType}
              token={token}
              onTokenChange={setToken}
              username={username}
              onUsernameChange={setUsername}
              disabled={busyAction === "connect"}
            />
            <button
              className="inline-flex items-center gap-2 rounded-md bg-primary px-4 py-2 font-semibold text-white transition hover:bg-primary-active disabled:cursor-not-allowed disabled:bg-primary/45"
              type="submit"
              disabled={busyAction === "connect"}
              aria-busy={busyAction === "connect"}
            >
              {busyAction === "connect" && <Spinner className="h-4 w-4" />}
              {busyAction === "connect" ? "Saving..." : "Connect repository"}
            </button>
          </form>
        )}

        <div className="mt-5 grid grid-cols-2 gap-2">
          <RepoActionButton
            label="Clone"
            busy={busyAction === "clone"}
            disabled={busyAction !== null || statusData?.cloned === true || !workspace.repo_url}
            onClick={() =>
              void runAction("clone", async () => {
                const response = await cloneRepository(workspace.id);
                // Prepare the environment (toolchain + dependencies) from mise.toml.
                // Fire-and-forget — the Preview tab polls progress. The app itself is
                // started on demand from the Preview "Run App" button.
                void setupWorkspaceEnvironment(workspace.id).catch(() => undefined);
                return `${response.message} Preparing the environment…`;
              })
            }
          />
          <RepoActionButton
            label="Fetch"
            busy={busyAction === "fetch"}
            disabled={busyAction !== null || statusData?.cloned !== true}
            onClick={() =>
              void runAction("fetch", async () => {
                const response = await fetchRepository(workspace.id, worktreeId);
                return response.message;
              })
            }
          />
          <RepoActionButton
            label="Pull"
            busy={busyAction === "pull"}
            disabled={busyAction !== null || statusData?.cloned !== true}
            onClick={() =>
              void runAction("pull", async () => {
                // Pull the branch the Changes view is showing — a worktree when one is active,
                // otherwise the base clone.
                const response = active
                  ? await pullWorktree(workspace.id, active.id)
                  : await pullRepository(workspace.id);
                return response.message;
              })
            }
          />
          <RepoActionButton
            label="Push"
            busy={busyAction === "push"}
            disabled={busyAction !== null || statusData?.cloned !== true}
            onClick={() =>
              void runAction("push", async () => {
                const response = active
                  ? await pushWorktree(workspace.id, active.id)
                  : await pushRepository(workspace.id);
                return response.message;
              })
            }
          />
        </div>

        <form className="mt-5 space-y-3" onSubmit={handleCommit}>
          <TextInput label="Commit message" value={commitMessage} onChange={setCommitMessage} />
          <button
            className="inline-flex items-center gap-2 rounded-md bg-primary px-4 py-2 font-semibold text-white transition hover:bg-primary-active disabled:cursor-not-allowed disabled:bg-primary/45"
            type="submit"
            disabled={busyAction === "commit" || statusData?.cloned !== true}
            aria-busy={busyAction === "commit"}
          >
            {busyAction === "commit" && <Spinner className="h-4 w-4" />}
            {busyAction === "commit" ? "Committing..." : "Commit changes"}
          </button>
        </form>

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
      </div>

      <div className="rounded-md border border-line bg-white p-5 shadow-soft">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <div className="inline-flex rounded-md border border-line bg-panel p-0.5 text-sm font-medium">
                {(["changes", "history"] as const).map((tab) => (
                  <button
                    key={tab}
                    type="button"
                    className={`rounded px-3 py-1 capitalize transition ${
                      rightTab === tab
                        ? "bg-white text-ink shadow-soft"
                        : "text-ink/55 hover:text-ink"
                    }`}
                    onClick={() => setRightTab(tab)}
                  >
                    {tab}
                  </button>
                ))}
              </div>
              <span className="rounded-full bg-line px-2 py-0.5 font-mono text-xs text-ink/65">
                {active?.branch ?? statusData?.branch ?? workspace.default_branch}
                {!active && <span className="ml-1 font-sans text-ink/45">base</span>}
              </span>
            </div>
            <p className="mt-1 text-sm text-ink/60">
              {rightTab === "history"
                ? historyLoading
                  ? "Loading history"
                  : `${history.length} commit${history.length === 1 ? "" : "s"}`
                : repoState.status === "ready"
                  ? statusData?.is_clean
                    ? "Working tree clean"
                    : `${statusData?.files.length ?? 0} changed file${
                        statusData?.files.length === 1 ? "" : "s"
                      }`
                  : "Checking repository"}
            </p>
          </div>
          <button
            className="rounded-md border border-line bg-white px-3 py-2 text-sm font-medium transition hover:bg-panel"
            type="button"
            onClick={() =>
              void (rightTab === "history" ? loadHistory() : loadRepositoryStatus())
            }
          >
            Refresh
          </button>
        </div>

        {rightTab === "changes" && (
          <>
            {repoState.status === "loading" && (
              <div className="mt-4">
                <LoadingState message="Loading repository status..." />
              </div>
            )}
            {repoState.status === "error" && (
              <div className="mt-4">
                <ErrorState message={repoState.message} />
              </div>
            )}
            {repoState.status === "ready" && (
              <div className="mt-4 grid gap-4 lg:grid-cols-[280px_minmax(0,1fr)]">
                <div className="space-y-2">
                  {repoState.data.files.length === 0 && (
                    <div className="rounded-md border border-dashed border-line bg-white p-4 text-sm text-ink/65">
                      No changed files.
                    </div>
                  )}
                  {repoState.data.files.length > 0 && (
                    <div className="flex justify-end">
                      <button
                        type="button"
                        disabled={busyAction !== null}
                        onClick={() => setPendingDiscard({ path: null })}
                        className="text-xs font-medium text-danger/80 transition hover:text-danger disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        Discard all
                      </button>
                    </div>
                  )}
                  {repoState.data.files.map((file) => (
                    <div
                      key={`${file.status}-${file.path}`}
                      className={`flex items-center gap-1 rounded-md border pr-1 transition ${
                        file.path === selectedPath
                          ? "border-ink bg-white"
                          : "border-line bg-white hover:bg-panel"
                      }`}
                    >
                      <button
                        className="flex min-w-0 flex-1 items-center justify-between gap-3 px-3 py-2 text-left"
                        type="button"
                        onClick={() => setSelectedPath(file.path)}
                      >
                        <span className="min-w-0 truncate font-mono text-sm">{file.path}</span>
                        <span className="shrink-0 rounded bg-line px-2 py-1 font-mono text-xs">
                          {file.status}
                        </span>
                      </button>
                      <button
                        type="button"
                        aria-label={`Discard changes to ${file.path}`}
                        disabled={busyAction !== null}
                        onClick={() => setPendingDiscard({ path: file.path })}
                        className="shrink-0 rounded border border-line px-2 py-1 text-xs font-medium text-ink/70 transition hover:border-danger/40 hover:bg-danger/10 hover:text-danger disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        Discard
                      </button>
                    </div>
                  ))}
                </div>

                <div className="min-w-0 rounded-md border border-line bg-white">
                  <div className="border-b border-line px-3 py-2">
                    <p className="truncate font-mono text-sm font-semibold">
                      {selectedFile?.path ?? "No file selected"}
                    </p>
                  </div>
                  <div className="p-3">
                    {selectedPath && diff ? (
                      <DiffView diff={diff} />
                    ) : (
                      <p className="p-1 text-xs text-ink/60">
                        Select a changed file to view its diff.
                      </p>
                    )}
                  </div>
                </div>
              </div>
            )}
          </>
        )}

        {rightTab === "history" && (
          <>
            {historyLoading && (
              <div className="mt-4">
                <LoadingState message="Loading history..." />
              </div>
            )}
            {historyError && (
              <div className="mt-4">
                <ErrorState message={historyError} />
              </div>
            )}
            {!historyLoading && !historyError && (
              <div className="mt-4 grid gap-4 lg:grid-cols-[280px_minmax(0,1fr)]">
                <div className="max-h-[460px] space-y-2 overflow-auto">
                  {history.length === 0 && (
                    <div className="rounded-md border border-dashed border-line bg-white p-4 text-sm text-ink/65">
                      No commits on this branch yet.
                    </div>
                  )}
                  {history.map((commit) => (
                    <button
                      key={commit.hash}
                      type="button"
                      className={`flex w-full flex-col gap-1 rounded-md border px-3 py-2 text-left transition ${
                        commit.hash === selectedCommit
                          ? "border-ink bg-white"
                          : "border-line bg-white hover:bg-panel"
                      }`}
                      onClick={() => setSelectedCommit(commit.hash)}
                    >
                      <span className="truncate text-sm font-medium text-ink">
                        {commit.subject}
                      </span>
                      <span className="flex items-center gap-2 text-xs text-ink/55">
                        <span className="rounded bg-line px-1.5 py-0.5 font-mono">
                          {commit.short_hash}
                        </span>
                        <span className="min-w-0 truncate">{commit.author_name}</span>
                        <span className="shrink-0">{formatCommitTime(commit.date)}</span>
                      </span>
                    </button>
                  ))}
                </div>

                <div className="min-w-0 rounded-md border border-line bg-white">
                  <div className="border-b border-line px-3 py-2">
                    <p className="truncate font-mono text-sm font-semibold">
                      {commitDetail
                        ? `${commitDetail.short_hash} · ${commitDetail.subject}`
                        : "No commit selected"}
                    </p>
                    {commitDetail && (
                      <p className="mt-0.5 truncate text-xs text-ink/55">
                        {commitDetail.author_name} · {commitDetail.date}
                      </p>
                    )}
                  </div>
                  <div className="p-3">
                    {commitDetail ? (
                      <>
                        {commitDetail.body && (
                          <pre className="mb-3 whitespace-pre-wrap break-words font-mono text-xs text-ink/70">
                            {commitDetail.body}
                          </pre>
                        )}
                        <DiffView diff={commitDetail.diff} />
                      </>
                    ) : (
                      <p className="p-1 text-xs text-ink/60">
                        Select a commit to view its changes.
                      </p>
                    )}
                  </div>
                </div>
              </div>
            )}
          </>
        )}
      </div>

      {pendingDiscard && (
        <ConfirmModal
          title={pendingDiscard.path ? "Discard file changes?" : "Discard all changes?"}
          body={
            pendingDiscard.path
              ? `Uncommitted changes to "${pendingDiscard.path}" will be permanently lost.`
              : "All uncommitted changes on this branch will be permanently lost."
          }
          confirmLabel="Discard"
          busy={busyAction === "discard"}
          onCancel={() => setPendingDiscard(null)}
          onConfirm={() => void handleDiscard(pendingDiscard.path)}
        />
      )}
    </section>
  );
}

function RepoActionButton({
  label,
  disabled,
  busy = false,
  onClick,
}: {
  label: string;
  disabled: boolean;
  busy?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      className="inline-flex items-center justify-center gap-2 rounded-md border border-line bg-white px-3 py-2 text-sm font-semibold transition hover:bg-panel disabled:cursor-not-allowed disabled:opacity-50"
      type="button"
      disabled={disabled}
      aria-busy={busy}
      onClick={onClick}
    >
      {busy && <Spinner />}
      {label}
    </button>
  );
}
