import { useId, useRef, useState } from "react";
import { HelpCircle, Play } from "lucide-react";

import { GLOSSARY, type GlossaryTerm } from "../../lib/glossary";

/**
 * Plan 14 E6: the "?" of the Floor page. It opens, in place, a way to replay the tour and the
 * glossary as a plain list (`lib/glossary.ts` stays the only source of the explanations).
 */
export function HelpMenu({ onTour }: { onTour: () => void }) {
  const [open, setOpen] = useState(false);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const id = useId();

  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        aria-expanded={open}
        aria-controls={id}
        aria-label="Help: tour and glossary"
        onClick={() => setOpen((value) => !value)}
        className="ml-auto inline-flex h-7 w-7 items-center justify-center rounded-md text-muted transition hover:bg-white hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
      >
        <HelpCircle className="h-4 w-4" aria-hidden="true" />
      </button>
      {open && (
        <div
          id={id}
          role="region"
          aria-label="Help"
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              event.stopPropagation();
              setOpen(false);
              buttonRef.current?.focus();
            }
          }}
          className="basis-full border-t border-line pt-2 text-sm font-normal"
        >
          <button
            type="button"
            onClick={() => {
              setOpen(false);
              // This button goes with the panel: the tour returns focus to the "?" instead.
              buttonRef.current?.focus();
              onTour();
            }}
            className="inline-flex min-h-[28px] items-center gap-1.5 rounded-md border border-line bg-white px-3 text-sm font-medium text-ink transition hover:bg-panel focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
          >
            <Play className="h-3.5 w-3.5" aria-hidden="true" />
            Take the tour
          </button>
          <h3 className="mt-3 text-xs font-semibold uppercase tracking-wide text-muted">Glossary</h3>
          <dl className="mt-1 max-h-[40vh] space-y-2 overflow-y-auto pr-1">
            {(Object.keys(GLOSSARY) as GlossaryTerm[]).map((term) => (
              <div key={term}>
                <dt className="font-semibold text-ink">{term}</dt>
                <dd className="text-body">{GLOSSARY[term]}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}
    </>
  );
}
