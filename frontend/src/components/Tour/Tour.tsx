import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";

export type TourStep = {
  /** CSS selectors of the step's target, tried in order; the first visible one is used. */
  targets: string[];
  title: string;
  body: string;
};

const DIALOG_WIDTH = 320;
const MARGIN = 12;

function findTarget(selectors: string[]): HTMLElement | null {
  for (const selector of selectors) {
    for (const element of document.querySelectorAll<HTMLElement>(selector)) {
      // A target in a hidden tab has no box.
      if (element.getClientRects().length > 0) return element;
    }
  }
  return null;
}

function placement(rect: DOMRect | null): CSSProperties {
  const width = Math.min(DIALOG_WIDTH, window.innerWidth - 2 * MARGIN);
  if (!rect) {
    return { top: 96, left: Math.max(MARGIN, (window.innerWidth - width) / 2), width };
  }
  const left = Math.min(Math.max(MARGIN, rect.left), window.innerWidth - width - MARGIN);
  // Below the target while it sits in the upper part of the screen, else above it.
  return rect.bottom < window.innerHeight * 0.6
    ? { top: rect.bottom + MARGIN, left, width }
    : { bottom: window.innerHeight - rect.top + MARGIN, left, width };
}

/**
 * Plan 14 E6: a short, dependency-free tour. Each step is a non-modal dialog next to its target,
 * which gets an outline; the page stays usable behind it. Focus moves into the dialog and goes
 * back where it was when the tour ends. Escape skips. Nothing moves or scrolls by itself.
 */
export function Tour({ steps, onClose }: { steps: readonly TourStep[]; onClose: () => void }) {
  const [index, setIndex] = useState(0);
  const [rect, setRect] = useState<DOMRect | null>(null);
  const headingRef = useRef<HTMLHeadingElement | null>(null);
  const returnTo = useRef<HTMLElement | null>(
    document.activeElement instanceof HTMLElement ? document.activeElement : null,
  );
  const id = useId();
  const step = steps[index];
  const last = index === steps.length - 1;

  useLayoutEffect(() => {
    const measure = () => {
      const target = findTarget(step.targets);
      setRect(target ? target.getBoundingClientRect() : null);
    };
    measure();
    window.addEventListener("resize", measure);
    window.addEventListener("scroll", measure, true);
    return () => {
      window.removeEventListener("resize", measure);
      window.removeEventListener("scroll", measure, true);
    };
  }, [step]);

  useEffect(() => {
    headingRef.current?.focus();
  }, [index]);

  // Focus goes back where it was when the tour ends, however it ends.
  useEffect(() => {
    const previous = returnTo.current;
    return () => {
      if (previous?.isConnected) previous.focus();
    };
  }, []);

  const close = useCallback(() => onClose(), [onClose]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        close();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [close]);

  const button =
    "inline-flex min-h-[28px] items-center rounded-md px-3 text-sm font-medium transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary";

  return createPortal(
    <>
      {rect && (
        <div
          aria-hidden="true"
          data-testid="tour-highlight"
          className="pointer-events-none fixed z-40 rounded-md ring-2 ring-primary ring-offset-2"
          style={{ top: rect.top, left: rect.left, width: rect.width, height: rect.height }}
        />
      )}
      <div
        role="dialog"
        aria-labelledby={`${id}-title`}
        aria-describedby={`${id}-body`}
        className="fixed z-50 rounded-md border border-line-strong bg-white p-4 text-sm"
        style={placement(rect)}
      >
        <p className="text-xs font-medium text-muted">
          Step {index + 1} of {steps.length}
        </p>
        <h2
          id={`${id}-title`}
          ref={headingRef}
          tabIndex={-1}
          className="mt-1 text-base font-semibold text-ink focus:outline-none"
        >
          {step.title}
        </h2>
        <p id={`${id}-body`} className="mt-1 leading-6 text-body">
          {step.body}
        </p>
        <div className="mt-3 flex items-center justify-between gap-2">
          <button type="button" onClick={close} className={`${button} text-body underline`}>
            Skip tour
          </button>
          <div className="flex gap-2">
            {index > 0 && (
              <button
                type="button"
                onClick={() => setIndex(index - 1)}
                className={`${button} border border-line bg-white text-ink hover:bg-panel`}
              >
                Back
              </button>
            )}
            <button
              type="button"
              onClick={() => (last ? close() : setIndex(index + 1))}
              className={`${button} bg-ink text-white hover:bg-ink/85`}
            >
              {last ? "Done" : "Next"}
            </button>
          </div>
        </div>
      </div>
    </>,
    document.body,
  );
}
