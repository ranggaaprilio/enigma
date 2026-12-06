import { useEffect, useRef, useState } from "react";
import { ClipboardCheck, ListChecks, ShieldCheck, Wrench } from "lucide-react";

import type { Gate } from "../../lib/workGates";
import { InfoTip } from "../ui/InfoTip";

function iconOf(gate: Gate) {
  if (gate.item.type === "spec_phase") return ClipboardCheck;
  if (gate.item.type === "spec_qa") return ListChecks;
  return gate.item.source === "setup" ? Wrench : ShieldCheck;
}

const keyOf = (gate: Gate) => `${gate.item.type}:${gate.item.id}`;

/**
 * Plan 14 E5: what waits for this person in this workspace, above the Floor. Each entry selects
 * its work item and opens the tab where it is decided. Nothing waiting: no strip. A new entry is
 * announced politely (the live region stays in the page, so the first one is heard too).
 */
export function ReviewStrip({ gates, onOpen }: { gates: Gate[]; onOpen: (gate: Gate) => void }) {
  const [announcement, setAnnouncement] = useState("");
  const seen = useRef<Set<string> | null>(null);

  useEffect(() => {
    const before = seen.current;
    // The first read is what was already there; only later arrivals are news.
    if (before !== null) {
      const fresh = gates.filter((gate) => !before.has(keyOf(gate)));
      if (fresh.length === 1) {
        setAnnouncement(`New for your review: ${fresh[0].label}, ${fresh[0].item.title}`);
      } else if (fresh.length > 1) {
        setAnnouncement(`${fresh.length} new items for your review`);
      }
    }
    seen.current = new Set(gates.map(keyOf));
  }, [gates]);

  return (
    <>
      <p className="sr-only" aria-live="polite">
        {announcement}
      </p>
      {gates.length > 0 && (
        <section
          aria-labelledby="review-strip-heading"
          className="mb-3 flex flex-wrap items-center gap-2 rounded-md border border-line bg-panel px-3 py-2"
        >
          <h2 id="review-strip-heading" className="flex items-center gap-1 text-sm font-semibold text-ink">
            Needs your review <InfoTip term="Gate" />
            <span className="ml-1 rounded-full bg-white px-2 py-0.5 text-xs font-medium text-body ring-1 ring-line">
              {gates.length} waiting
            </span>
          </h2>
          <ul className="flex flex-wrap gap-2">
            {gates.map((gate) => {
              const Icon = iconOf(gate);
              return (
                <li key={keyOf(gate)}>
                  <button
                    type="button"
                    onClick={() => onOpen(gate)}
                    className="inline-flex min-h-[28px] max-w-[22rem] items-center gap-1.5 rounded-md border border-line bg-white px-2.5 text-sm text-ink transition hover:border-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                  >
                    <Icon className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
                    <span className="shrink-0 font-medium">{gate.label}</span>
                    <span className="truncate text-body">· {gate.item.title}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      )}
    </>
  );
}
