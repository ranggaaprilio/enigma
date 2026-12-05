/**
 * Plan 12 C6: the notification stream's `agent_request` hints, passed on to whoever draws
 * requests. The stream belongs to the shell's bell; a hint only says "refetch", so a window
 * event with no payload is enough. It also fires when the stream (re)connects: hints sent
 * while it was down are lost, so a listener refetches then too.
 */
const EVENT_NAME = "enigma:agent-request-hint";

export function announceAgentRequestHint(): void {
  window.dispatchEvent(new Event(EVENT_NAME));
}

/** Calls `listener` on every hint; returns the unsubscribe. */
export function onAgentRequestHint(listener: () => void): () => void {
  window.addEventListener(EVENT_NAME, listener);
  return () => window.removeEventListener(EVENT_NAME, listener);
}
