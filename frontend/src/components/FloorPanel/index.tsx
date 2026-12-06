import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  ApiError,
  getAgentFloor,
  type AgentFloorResponse,
  type AgentRequestResponse,
} from "../../lib/api";
import { onAgentRequestHint } from "../../lib/agentRequestHint";
import { useAgentRunStream } from "../../lib/useAgentRunStream";
import { useMediaQuery } from "../../lib/useMediaQuery";
import { InfoTip } from "../ui/InfoTip";
import { FloorCanvas } from "./FloorCanvas";
import { buildFloor, floorSummary, lastToolCall, plain, type Station } from "./floorModel";

/** While something moves the hints and the run's stream do the work; this is the fallback. */
const BUSY_POLL_MS = 10_000;
const IDLE_POLL_MS = 30_000;
/**
 * Plan 14 E3: below this canvas width the roles are laid out around the orchestrator. The wide
 * row is 1 000 px; in the Floor page's middle column it would be drawn at half size.
 */
const NARROW_BELOW_PX = 760;
/** A screen reader hears at most one floor summary in this long (it never interrupts). */
const ANNOUNCE_EVERY_MS = 5_000;

/**
 * The summary for an `aria-live="polite"` region: empty until something changes after the first
 * read (opening the page is not news), then at most one update per `ANNOUNCE_EVERY_MS`, always
 * ending on the newest text.
 */
function useThrottledAnnouncement(text: string | null): string {
  const [announced, setAnnounced] = useState("");
  const first = useRef<string | null>(null);
  const lastAt = useRef(0);
  useEffect(() => {
    if (text === null) return;
    if (first.current === null) {
      first.current = text;
      return;
    }
    if (text === announced || (text === first.current && announced === "")) return;
    const wait = Math.max(0, lastAt.current + ANNOUNCE_EVERY_MS - Date.now());
    const timer = window.setTimeout(() => {
      lastAt.current = Date.now();
      setAnnounced(text);
    }, wait);
    return () => window.clearTimeout(timer);
  }, [text, announced]);
  return announced;
}

/** One request, opened: `need` and `result` are an agent's text and stay text nodes. */
function RequestRow({
  request,
  open,
  onToggle,
  onOpenRun,
}: {
  request: AgentRequestResponse;
  open: boolean;
  onToggle: () => void;
  onOpenRun: (runId: string) => void;
}) {
  const runButton = "text-primary underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary";
  return (
    <li className="rounded-md border border-line bg-white">
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        className="flex w-full flex-wrap items-center gap-2 px-3 py-2 text-left text-sm text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
      >
        <span className="font-semibold">
          {request.from_role} asked {request.to_role}
        </span>
        <span className="rounded-full border border-line px-2 py-0.5 text-xs font-semibold text-body">
          {request.status}
        </span>
        <span className="min-w-0 flex-1 truncate text-muted">{plain(request.need)}</span>
      </button>
      {open && (
        <div className="space-y-2 border-t border-line px-3 py-2 text-sm text-body">
          <p className="whitespace-pre-wrap break-words">{plain(request.need)}</p>
          {request.result && (
            <p className="whitespace-pre-wrap break-words border-l-2 border-line pl-3">
              {plain(request.result)}
            </p>
          )}
          <p className="flex flex-wrap gap-3 text-xs">
            {request.handler_run_id && (
              <button
                type="button"
                className={runButton}
                onClick={() => onOpenRun(request.handler_run_id as string)}
              >
                Show the {request.to_role} run
              </button>
            )}
            {request.answer_run_id && (
              <button
                type="button"
                className={runButton}
                onClick={() => onOpenRun(request.answer_run_id as string)}
              >
                Show the answer's run
              </button>
            )}
          </p>
        </div>
      )}
    </li>
  );
}

/**
 * Plan 12 C6: the floor of one conversation. Postgres is the authority: the floor endpoint is
 * read on open, on every `agent_request` hint (and stream reconnect), when the active run
 * ends, and on a slow poll; the active run's stream only adds its last tool call.
 *
 * Plan 14 E3: the Floor page chooses the conversation and owns the selection; a station or a
 * request's run is shown in its detail panel, not on another page.
 */
export function FloorPanel({
  workspaceId,
  sessionId,
  selectedRunId,
  selectedVerificationId,
  onSelectStation,
  onOpenRun,
  emptyState,
  fixedFloor,
  note,
}: {
  workspaceId: string;
  /** The conversation drawn; null when the workspace has none (`emptyState` is shown). */
  sessionId: string | null;
  selectedRunId: string | null;
  selectedVerificationId: string | null;
  onSelectStation: (station: Station) => void;
  onOpenRun: (runId: string) => void;
  emptyState: ReactNode;
  /**
   * Plan 14 E4: draw this instead of reading a conversation's floor (a workflow before
   * implement, a setup run alone). Nothing is fetched or polled; null draws `emptyState`.
   */
  fixedFloor?: AgentFloorResponse | null;
  /** One line under the description (a planned item: when the roles join). */
  note?: ReactNode;
}) {
  const [fetched, setFloor] = useState<AgentFloorResponse | null>(null);
  const fixed = fixedFloor !== undefined;
  const floor = fixed ? fixedFloor : fetched;
  const [failed, setFailed] = useState(false);
  /** The conversation is gone (deleted, or a link to another workspace's): nothing to retry. */
  const [missing, setMissing] = useState(false);
  const [pollRetry, setPollRetry] = useState(0);
  const [openRequestId, setOpenRequestId] = useState<string | null>(null);
  const narrowViewport = useMediaQuery("(max-width: 767px)");
  const reducedMotion = useMediaQuery("(prefers-reduced-motion: reduce)");
  // The layout follows the space the canvas has, not the window: the Floor page is three
  // columns wide. Where nothing measures (jsdom) the window's width decides, as before.
  const sectionRef = useRef<HTMLElement | null>(null);
  const [width, setWidth] = useState<number | null>(null);
  const narrow = width !== null ? width < NARROW_BELOW_PX : narrowViewport;

  const selected = fixed ? (fixedFloor ? "fixed" : null) : sessionId;

  useEffect(() => {
    const element = sectionRef.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver((entries) => {
      const measured = entries[0]?.contentRect?.width;
      if (typeof measured === "number" && measured > 0) setWidth(measured);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [selected]);
  const latest = useRef(0);

  const refresh = useCallback(async () => {
    // Only the newest read is applied: a hint, the poll and the run's end can overlap, and an
    // older answer (or one for a conversation the person has left) must not win.
    latest.current += 1;
    const read = latest.current;
    if (!selected || fixed) return;
    try {
      const next = await getAgentFloor(workspaceId, selected);
      if (latest.current !== read) return;
      setFloor(next);
      setFailed(false);
    } catch (caught) {
      if (latest.current !== read) return;
      if (caught instanceof ApiError && caught.status === 404) {
        setMissing(true);
        return;
      }
      setFailed(true);
      setPollRetry((count) => count + 1);
    }
  }, [workspaceId, selected, fixed]);

  useEffect(() => {
    setFloor(null);
    setFailed(false);
    setMissing(false);
    setOpenRequestId(null);
    void refresh();
  }, [refresh]);

  useEffect(() => onAgentRequestHint(() => void refresh()), [refresh]);

  const activeRunId =
    floor?.runs.find((run) => run.status === "thinking" || run.status === "executing")?.id ?? null;
  const { events } = useAgentRunStream(workspaceId, activeRunId, {
    enabled: activeRunId !== null,
    onTerminal: () => void refresh(),
  });
  const lastTool = useMemo(() => lastToolCall(events), [events]);
  const model = useMemo(() => (floor ? buildFloor(floor, lastTool) : null), [floor, lastTool]);
  const busy = model?.stations.some((station) => station.state !== "idle") ?? false;
  const announcement = useThrottledAnnouncement(model ? floorSummary(model) : null);
  const selectedStationId =
    model?.stations.find(
      (station) =>
        (selectedRunId !== null && station.runId === selectedRunId) ||
        (selectedVerificationId !== null && station.verificationId === selectedVerificationId),
    )?.id ?? null;

  useEffect(() => {
    if (!selected || missing || fixed) return;
    const timer = window.setTimeout(() => void refresh(), busy ? BUSY_POLL_MS : IDLE_POLL_MS);
    return () => window.clearTimeout(timer);
    // `floor` re-arms the timer after every refresh, `pollRetry` after a failed one.
  }, [selected, missing, fixed, busy, floor, pollRetry, refresh]);

  if (!selected) {
    return (
      <section aria-label="Floor" className="rounded-md border border-line bg-white p-5">
        <h2 className="flex items-center gap-1 text-base font-semibold text-ink">
          Floor <InfoTip term="Floor" />
        </h2>
        {emptyState}
      </section>
    );
  }

  return (
    <section ref={sectionRef} aria-label="Floor" className="space-y-4">
      <div>
        <h2 className="flex items-center gap-1 text-base font-semibold text-ink">
          Floor <InfoTip term="Floor" />
        </h2>
        <p className="text-sm text-muted">
          Who is working, who asked whom for what, and where the work is in the loop. Select a
          role to see its run.
        </p>
        {note && <p className="mt-1 text-sm text-body">{note}</p>}
      </div>
      <p aria-live="polite" className="sr-only" data-testid="floor-announcement">
        {announcement}
      </p>

      {missing && (
        <p role="alert" className="text-sm text-body">
          This conversation no longer exists. Pick another one.
        </p>
      )}

      {failed && (
        <p role="alert" className="text-sm text-danger">
          The floor could not be loaded. Trying again.
        </p>
      )}

      {model && floor ? (
        <>
          <FloorCanvas
            model={model}
            narrow={narrow}
            reducedMotion={reducedMotion}
            onOpenRequest={setOpenRequestId}
            selectedStationId={selectedStationId}
            onSelectStation={onSelectStation}
          />
          <div>
            <h3 className="flex items-center gap-1 text-sm font-semibold text-ink">
              Requests <InfoTip term="Request" />
            </h3>
            {floor.requests.length === 0 ? (
              <p className="mt-1 text-sm text-muted">No role has asked another for anything yet.</p>
            ) : (
              <ul className="mt-2 space-y-2">
                {floor.requests.map((request) => (
                  <RequestRow
                    key={request.id}
                    request={request}
                    open={openRequestId === request.id}
                    onToggle={() =>
                      setOpenRequestId((current) => (current === request.id ? null : request.id))
                    }
                    onOpenRun={onOpenRun}
                  />
                ))}
              </ul>
            )}
          </div>
        </>
      ) : (
        !failed && !missing && <p className="text-sm text-muted">Loading the floor…</p>
      )}
    </section>
  );
}
