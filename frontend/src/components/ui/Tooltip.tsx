import {
  cloneElement,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type MouseEvent,
  type PointerEvent,
  type ReactElement,
} from "react";
import { createPortal } from "react-dom";

const SHOW_DELAY_MS = 300;
// Long enough to cross the gap between the trigger and the bubble (WCAG 1.4.13: hoverable).
const HIDE_DELAY_MS = 120;
const GAP_PX = 6;
const MARGIN_PX = 8;

type TooltipProps = {
  /** Plain text: a tooltip never holds links or buttons. */
  content: string;
  /** One focusable element (a button, a link, or an element with `tabIndex={0}`). */
  children: ReactElement<{ "aria-describedby"?: string }>;
  /**
   * `false` when the text repeats the trigger's accessible name (an icon button whose
   * `aria-label` says the same): the bubble is then hidden from assistive technology so the
   * name is not read twice.
   */
  describe?: boolean;
  /** A click on the trigger pins the bubble open; touch has no hover (`InfoTip`). */
  toggleOnClick?: boolean;
};

/**
 * Plan 14 E1: a tooltip that keyboard and touch users can reach, unlike `title=`. Shows on hover
 * after a short delay and at once on keyboard focus; hides on blur, on leaving, and on Escape;
 * the bubble can be hovered. The bubble is always in the DOM (hidden while closed), so
 * `aria-describedby` resolves whether or not it is showing. It is portalled with fixed
 * coordinates, so an `overflow: hidden` ancestor never clips it.
 */
export function Tooltip({ content, children, describe = true, toggleOnClick = false }: TooltipProps) {
  const id = useId();
  const wrapperRef = useRef<HTMLSpanElement>(null);
  const bubbleRef = useRef<HTMLDivElement>(null);
  const showTimer = useRef<number | null>(null);
  const hideTimer = useRef<number | null>(null);
  const [open, setOpen] = useState(false);
  const [pinned, setPinned] = useState(false);
  const [style, setStyle] = useState<CSSProperties>({ position: "fixed", top: 0, left: 0 });
  // After Escape the bubble stays closed until the pointer or focus leaves and comes back.
  const dismissed = useRef(false);

  const clearTimers = useCallback(() => {
    if (showTimer.current !== null) window.clearTimeout(showTimer.current);
    if (hideTimer.current !== null) window.clearTimeout(hideTimer.current);
    showTimer.current = null;
    hideTimer.current = null;
  }, []);

  const close = useCallback(() => {
    clearTimers();
    setOpen(false);
    setPinned(false);
  }, [clearTimers]);

  useEffect(() => clearTimers, [clearTimers]);

  const inTrigger = useCallback(
    (target: EventTarget | null) =>
      target instanceof Node && Boolean(wrapperRef.current?.contains(target)),
    [],
  );

  const place = useCallback(() => {
    const anchor = wrapperRef.current?.firstElementChild;
    const bubble = bubbleRef.current;
    if (!anchor || !bubble) return;
    const a = anchor.getBoundingClientRect();
    const b = bubble.getBoundingClientRect();
    const above = a.top - b.height - GAP_PX >= MARGIN_PX;
    const top = above ? a.top - b.height - GAP_PX : a.bottom + GAP_PX;
    const maxLeft = Math.max(MARGIN_PX, window.innerWidth - b.width - MARGIN_PX);
    const left = Math.min(Math.max(a.left + a.width / 2 - b.width / 2, MARGIN_PX), maxLeft);
    setStyle({ position: "fixed", top, left });
  }, []);

  useLayoutEffect(() => {
    if (!open) return;
    place();
    window.addEventListener("scroll", place, true);
    window.addEventListener("resize", place);
    return () => {
      window.removeEventListener("scroll", place, true);
      window.removeEventListener("resize", place);
    };
  }, [open, place]);

  useEffect(() => {
    if (!open) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      dismissed.current = true;
      close();
    }
    function onPointerDown(event: globalThis.PointerEvent) {
      const target = event.target;
      if (inTrigger(target)) return;
      if (target instanceof Node && bubbleRef.current?.contains(target)) return;
      close();
    }
    document.addEventListener("keydown", onKeyDown);
    if (pinned) document.addEventListener("pointerdown", onPointerDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", onPointerDown);
    };
  }, [open, pinned, close, inTrigger]);

  // The bubble is a React child of the wrapper (portalled), so entering it counts as entering
  // the wrapper: moving from the trigger onto the bubble cancels the pending hide.
  function handlePointerEnter(event: PointerEvent) {
    if (event.pointerType === "touch") return;
    if (hideTimer.current !== null) window.clearTimeout(hideTimer.current);
    hideTimer.current = null;
    if (open || dismissed.current || showTimer.current !== null) return;
    showTimer.current = window.setTimeout(() => {
      showTimer.current = null;
      setOpen(true);
    }, SHOW_DELAY_MS);
  }

  function handlePointerLeave(event: PointerEvent) {
    if (event.pointerType === "touch") return;
    if (showTimer.current !== null) window.clearTimeout(showTimer.current);
    showTimer.current = null;
    dismissed.current = false;
    if (pinned) return;
    hideTimer.current = window.setTimeout(() => {
      hideTimer.current = null;
      setOpen(false);
    }, HIDE_DELAY_MS);
  }

  function handleFocus() {
    if (dismissed.current) return;
    clearTimers();
    setOpen(true);
  }

  function handleBlur() {
    dismissed.current = false;
    close();
  }

  function handleClick(event: MouseEvent) {
    if (!toggleOnClick || !inTrigger(event.target)) return;
    clearTimers();
    dismissed.current = false;
    const next = !pinned;
    setPinned(next);
    setOpen(next);
  }

  const describedBy = [children.props["aria-describedby"], describe ? id : null]
    .filter(Boolean)
    .join(" ");

  return (
    <span
      ref={wrapperRef}
      className="contents"
      onPointerEnter={handlePointerEnter}
      onPointerLeave={handlePointerLeave}
      onFocus={handleFocus}
      onBlur={handleBlur}
      onClick={handleClick}
    >
      {cloneElement(children, { "aria-describedby": describedBy || undefined })}
      {createPortal(
        <div
          ref={bubbleRef}
          id={id}
          role={describe ? "tooltip" : undefined}
          aria-hidden={describe ? undefined : true}
          hidden={!open}
          style={style}
          className="z-50 max-w-xs rounded-md border border-line-strong bg-white px-2.5 py-1.5 text-left text-xs font-normal normal-case leading-snug tracking-normal text-ink"
        >
          {content}
        </div>,
        document.body,
      )}
    </span>
  );
}
