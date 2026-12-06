import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { useSearchParams } from "react-router";

export type TabItem = {
  /** Goes in the URL as `?tab=<id>`. */
  id: string;
  label: string;
  content: ReactNode;
  /**
   * Keep the panel mounted (hidden) after it was first shown, so its state survives a switch:
   * the terminal keeps its PTY session. Other panels mount only while they are selected.
   */
  keepMounted?: boolean;
};

/**
 * Plan 14 E2: the WAI-ARIA tabs pattern. Arrow keys move between tabs and select them,
 * `Home` / `End` jump to the ends, only the selected tab is in the tab order. The selection
 * lives in `?tab=` (other query parameters are kept), so a tab can be linked to; an unknown or
 * missing value selects the first tab.
 */
export function Tabs({
  label,
  items,
  param = "tab",
}: {
  label: string;
  items: TabItem[];
  /** The query parameter that holds the selection: two tab sets on one page need two names. */
  param?: string;
}) {
  const baseId = useId();
  const [searchParams, setSearchParams] = useSearchParams();
  const requested = searchParams.get(param);
  const selected = items.find((item) => item.id === requested) ?? items[0];
  const tabRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const [visited, setVisited] = useState<Set<string>>(() => new Set([selected.id]));

  useEffect(() => {
    setVisited((current) =>
      current.has(selected.id) ? current : new Set(current).add(selected.id),
    );
  }, [selected.id]);

  function select(id: string, focus = false) {
    setSearchParams(
      (current) => {
        const next = new URLSearchParams(current);
        next.set(param, id);
        return next;
      },
      { replace: true },
    );
    if (focus) tabRefs.current[id]?.focus();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLButtonElement>) {
    const index = items.findIndex((item) => item.id === selected.id);
    const last = items.length - 1;
    const target =
      event.key === "ArrowRight"
        ? index === last ? 0 : index + 1
        : event.key === "ArrowLeft"
          ? index === 0 ? last : index - 1
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? last
              : null;
    if (target === null) return;
    event.preventDefault();
    select(items[target].id, true);
  }

  const tabId = (id: string) => `${baseId}-tab-${id}`;
  const panelId = (id: string) => `${baseId}-panel-${id}`;

  return (
    <div className="space-y-4">
      <div role="tablist" aria-label={label} className="flex flex-wrap gap-1 border-b border-line">
        {items.map((item) => {
          const isSelected = item.id === selected.id;
          return (
            <button
              key={item.id}
              ref={(element) => {
                tabRefs.current[item.id] = element;
              }}
              type="button"
              role="tab"
              id={tabId(item.id)}
              aria-selected={isSelected}
              aria-controls={panelId(item.id)}
              tabIndex={isSelected ? 0 : -1}
              onClick={() => select(item.id)}
              onKeyDown={handleKeyDown}
              className={`-mb-px border-b-2 px-3 py-2 text-sm transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary ${
                isSelected
                  ? "border-primary font-semibold text-ink"
                  : "border-transparent text-body hover:text-ink"
              }`}
            >
              {item.label}
            </button>
          );
        })}
      </div>
      {items.map((item) => {
        const isSelected = item.id === selected.id;
        const mounted = isSelected || (item.keepMounted === true && visited.has(item.id));
        if (!mounted) return null;
        return (
          <div
            key={item.id}
            role="tabpanel"
            id={panelId(item.id)}
            aria-labelledby={tabId(item.id)}
            hidden={!isSelected}
            tabIndex={0}
            className="focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
          >
            {item.content}
          </div>
        );
      })}
    </div>
  );
}
