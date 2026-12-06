import { useState } from "react";
import {
  Check,
  CheckCircle2,
  Circle,
  ClipboardList,
  Hand,
  Loader2,
  MessageSquare,
  Pencil,
  Plus,
  Trash2,
  Wrench,
  X,
  XCircle,
  type LucideIcon,
} from "lucide-react";

import {
  filterWorkItems,
  WORK_STATUS_LABEL,
  type WorkFilter,
  type WorkItem,
  type WorkStatus,
} from "../../lib/workItems";
import { ConfirmModal } from "../ui/ConfirmModal";

type Icon = LucideIcon;

const KIND: Record<WorkItem["kind"], { label: string; icon: Icon }> = {
  quick: { label: "Quick", icon: MessageSquare },
  planned: { label: "Planned", icon: ClipboardList },
  setup: { label: "Setup", icon: Wrench },
};

const STATUS_ICON: Record<WorkStatus, { icon: Icon; className: string }> = {
  working: { icon: Loader2, className: "animate-spin text-primary motion-reduce:animate-none" },
  needs_you: { icon: Hand, className: "text-warn" },
  done: { icon: CheckCircle2, className: "text-signal" },
  error: { icon: XCircle, className: "text-danger" },
  idle: { icon: Circle, className: "text-muted" },
};

const FILTERS: { id: WorkFilter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "needs_you", label: "Needs you" },
  { id: "active", label: "Active" },
];

function formatRelative(iso: string): string {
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
  return `${days}d ago`;
}

const ring = "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary";

/**
 * Plan 14 E4: every piece of work in the workspace, one row each: a kind icon and a status
 * (icon + text), newest activity first. Quick conversations can be renamed and deleted here (they
 * were `SessionList`); a planned workflow and a setup run are only selected.
 */
export function WorkList({
  items,
  selectedId,
  loading,
  error,
  hasMore,
  onSelect,
  onNew,
  onLoadMore,
  onRename,
  onDelete,
}: {
  items: WorkItem[];
  selectedId: string | null;
  loading: boolean;
  error: string | null;
  /** More conversations can be paged in. */
  hasMore: boolean;
  onSelect: (item: WorkItem) => void;
  onNew: () => void;
  onLoadMore: () => void;
  onRename: (sessionId: string, title: string) => void;
  onDelete: (sessionId: string) => void;
}) {
  const [filter, setFilter] = useState<WorkFilter>("all");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState("");
  const [pendingDelete, setPendingDelete] = useState<WorkItem | null>(null);
  const shown = filterWorkItems(items, filter);

  const stopEditing = () => {
    setEditingId(null);
    setDraftTitle("");
  };
  const commitEditing = () => {
    const trimmed = draftTitle.trim();
    if (editingId && trimmed) onRename(editingId, trimmed);
    stopEditing();
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="shrink-0 space-y-3 border-b border-line px-4 py-3">
        <button
          type="button"
          onClick={onNew}
          className={`inline-flex w-full items-center justify-center gap-1.5 rounded-md bg-primary px-3 py-2 text-sm font-medium text-white transition hover:bg-primary-active ${ring}`}
          data-testid="new-work"
          data-tour="new-work"
        >
          <Plus className="h-4 w-4" aria-hidden="true" />
          New work
        </button>
        <div role="group" aria-label="Show" className="flex gap-1">
          {FILTERS.map((option) => {
            const count = filterWorkItems(items, option.id).length;
            return (
              <button
                key={option.id}
                type="button"
                aria-pressed={filter === option.id}
                onClick={() => setFilter(option.id)}
                className={`min-h-[28px] shrink-0 whitespace-nowrap rounded-full border px-2 text-xs font-medium transition ${ring} ${
                  filter === option.id
                    ? "border-ink bg-ink text-white"
                    : "border-line bg-white text-body hover:bg-panel"
                }`}
              >
                {option.label}
                {option.id !== "all" && <span> ({count})</span>}
              </button>
            );
          })}
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {error && items.length === 0 ? (
          <div role="alert" className="m-3 rounded-md border border-danger/30 bg-danger/5 px-4 py-3 text-sm text-danger">
            {error}
          </div>
        ) : !loading && items.length === 0 ? (
          <p className="m-3 rounded-md border border-dashed border-line bg-white px-4 py-8 text-center text-sm text-muted">
            No work yet. Start something with <strong>New work</strong>.
          </p>
        ) : shown.length === 0 && !loading ? (
          <p className="m-3 px-1 text-sm text-muted">Nothing here right now.</p>
        ) : (
          <ul aria-label="Work items" className="divide-y divide-line">
            {shown.map((item) => {
              const isSelected = item.id === selectedId;
              const kind = KIND[item.kind];
              const KindIcon = kind.icon;
              const status = STATUS_ICON[item.status];
              const StatusIcon = status.icon;
              if (item.kind === "quick" && item.id === editingId) {
                return (
                  <li key={item.id} className="flex items-center gap-1 px-3 py-2">
                    <input
                      autoFocus
                      value={draftTitle}
                      onChange={(event) => setDraftTitle(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") commitEditing();
                        if (event.key === "Escape") stopEditing();
                      }}
                      className="min-w-0 flex-1 rounded border border-line-strong bg-white px-2 py-1 text-sm text-ink outline-none focus:border-ink"
                      aria-label="Session title"
                    />
                    <button type="button" onClick={commitEditing} className={`rounded p-1 text-signal hover:bg-panel ${ring}`} aria-label="Save title">
                      <Check className="h-4 w-4" />
                    </button>
                    <button type="button" onClick={stopEditing} className={`rounded p-1 text-muted hover:bg-panel ${ring}`} aria-label="Cancel rename">
                      <X className="h-4 w-4" />
                    </button>
                  </li>
                );
              }
              return (
                <li key={`${item.kind}:${item.id}`} className="group relative">
                  <div
                    className={`flex items-start gap-2 border-l-2 pl-3 pr-2 transition-colors ${
                      isSelected ? "border-primary bg-white" : "border-transparent hover:bg-white"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => onSelect(item)}
                      aria-current={isSelected ? "true" : undefined}
                      className={`flex min-w-0 flex-1 items-start gap-2 py-2.5 text-left ${ring}`}
                    >
                      <KindIcon className="mt-0.5 h-4 w-4 shrink-0 text-muted" aria-hidden="true" />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium text-ink">{item.title}</span>
                        <span className="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-xs text-muted">
                          <span>{kind.label}</span>
                          <span aria-hidden="true">·</span>
                          <span className="inline-flex items-center gap-1 text-body">
                            <StatusIcon className={`h-3 w-3 ${status.className}`} aria-hidden="true" />
                            {WORK_STATUS_LABEL[item.status]}
                          </span>
                          <span aria-hidden="true">·</span>
                          <span>{formatRelative(item.activity)}</span>
                        </span>
                      </span>
                    </button>
                    {item.kind === "quick" && (
                      <div className="flex shrink-0 items-center gap-0.5 py-2.5 opacity-0 transition group-hover:opacity-100 focus-within:opacity-100">
                        <button
                          type="button"
                          onClick={() => {
                            setEditingId(item.id);
                            setDraftTitle(item.session.title ?? "");
                          }}
                          className={`rounded p-1 text-muted hover:bg-panel hover:text-ink ${ring}`}
                          aria-label="Rename session"
                        >
                          <Pencil className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => setPendingDelete(item)}
                          className={`rounded p-1 text-muted hover:bg-panel hover:text-danger ${ring}`}
                          aria-label="Delete session"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        )}

        {error && items.length > 0 && <p className="px-3 py-2 text-xs text-danger">{error}</p>}

        {hasMore && (
          <div className="border-t border-line px-3 py-3">
            <button
              type="button"
              onClick={onLoadMore}
              disabled={loading}
              className={`text-sm font-medium text-primary transition-colors hover:text-primary-active disabled:text-muted-soft ${ring}`}
            >
              {loading ? "Loading…" : "Load more conversations"}
            </button>
          </div>
        )}
      </div>

      {pendingDelete && (
        <ConfirmModal
          title="Delete session"
          body={`Delete “${pendingDelete.title}”? Its turns are kept in run history but removed from this conversation.`}
          confirmLabel="Delete"
          onCancel={() => setPendingDelete(null)}
          onConfirm={() => {
            onDelete(pendingDelete.id);
            setPendingDelete(null);
          }}
        />
      )}
    </div>
  );
}
