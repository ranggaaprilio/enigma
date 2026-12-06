/** Plan 14 E1: the first focusable element of every shell; jumps past the sidebar to `#content`. */
export function SkipLink() {
  return (
    <a
      href="#content"
      className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:rounded-md focus:border focus:border-line-strong focus:bg-white focus:px-3 focus:py-2 focus:text-sm focus:font-semibold focus:text-ink focus:outline-none focus:ring-2 focus:ring-primary"
    >
      Skip to content
    </a>
  );
}
