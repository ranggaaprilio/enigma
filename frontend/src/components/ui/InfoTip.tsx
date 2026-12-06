import { HelpCircle } from "lucide-react";

import { GLOSSARY, type GlossaryTerm } from "../../lib/glossary";
import { Tooltip } from "./Tooltip";

/**
 * Plan 14 E1: a "?" next to an Enigma term, explaining it from the glossary. 24 × 24 px (WCAG
 * 2.5.8); a tap pins it open on touch screens. Never put it inside a `<label>` or another button.
 */
export function InfoTip({ term }: { term: GlossaryTerm }) {
  return (
    <Tooltip content={GLOSSARY[term]} toggleOnClick>
      <button
        type="button"
        aria-label={`What is ${term.toLowerCase()}?`}
        className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full align-middle text-muted transition hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
      >
        <HelpCircle className="h-4 w-4" aria-hidden="true" />
      </button>
    </Tooltip>
  );
}
