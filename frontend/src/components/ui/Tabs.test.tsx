import { act, fireEvent, render, screen } from "@testing-library/react";
import { useEffect } from "react";
import { MemoryRouter, useLocation } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { Tabs, type TabItem } from "./Tabs";

let currentSearch = "";
function SearchSpy() {
  const location = useLocation();
  useEffect(() => {
    currentSearch = location.search;
  }, [location.search]);
  return null;
}

function renderTabs(initial = "/code", items?: TabItem[]) {
  const tabs: TabItem[] = items ?? [
    { id: "files", label: "Files", content: <p>Files panel</p> },
    { id: "repository", label: "Repository", content: <p>Repository panel</p> },
    { id: "terminal", label: "Terminal", content: <p>Terminal panel</p> },
  ];
  render(
    <MemoryRouter initialEntries={[initial]}>
      <Tabs label="Code" items={tabs} />
      <SearchSpy />
    </MemoryRouter>,
  );
}

describe("Tabs", () => {
  it("selects the first tab without a ?tab= and links tab and panel", () => {
    renderTabs();
    const tab = screen.getByRole("tab", { name: "Files" });
    expect(tab).toHaveAttribute("aria-selected", "true");
    expect(tab).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("tab", { name: "Terminal" })).toHaveAttribute("tabindex", "-1");
    const panel = screen.getByRole("tabpanel", { name: "Files" });
    expect(panel).toHaveTextContent("Files panel");
    expect(tab).toHaveAttribute("aria-controls", panel.id);
    expect(screen.getByRole("tablist", { name: "Code" })).toBeInTheDocument();
  });

  it("opens the tab named in the URL", () => {
    renderTabs("/code?tab=terminal");
    expect(screen.getByRole("tabpanel", { name: "Terminal" })).toBeInTheDocument();
  });

  it("falls back to the first tab for an unknown ?tab=", () => {
    renderTabs("/code?tab=nope");
    expect(screen.getByRole("tab", { name: "Files" })).toHaveAttribute("aria-selected", "true");
  });

  it("writes the selection to ?tab= and keeps the rest of the query", () => {
    renderTabs("/code?run=abc");
    fireEvent.click(screen.getByRole("tab", { name: "Repository" }));
    expect(screen.getByRole("tabpanel", { name: "Repository" })).toBeInTheDocument();
    const params = new URLSearchParams(currentSearch);
    expect(params.get("tab")).toBe("repository");
    expect(params.get("run")).toBe("abc");
  });

  it("moves and selects with the arrow keys, Home and End", () => {
    renderTabs();
    const files = screen.getByRole("tab", { name: "Files" });
    act(() => files.focus());
    fireEvent.keyDown(files, { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: "Repository" })).toHaveFocus();
    expect(screen.getByRole("tab", { name: "Repository" })).toHaveAttribute("aria-selected", "true");

    fireEvent.keyDown(screen.getByRole("tab", { name: "Repository" }), { key: "End" });
    expect(screen.getByRole("tab", { name: "Terminal" })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole("tab", { name: "Terminal" }), { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: "Files" })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole("tab", { name: "Files" }), { key: "ArrowLeft" });
    expect(screen.getByRole("tab", { name: "Terminal" })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole("tab", { name: "Terminal" }), { key: "Home" });
    expect(screen.getByRole("tab", { name: "Files" })).toHaveAttribute("aria-selected", "true");
  });

  it("unmounts an ordinary panel but keeps a keepMounted one alive, hidden", () => {
    const unmount = vi.fn();
    function Terminal() {
      useEffect(() => unmount, []);
      return <p>Terminal panel</p>;
    }
    renderTabs("/code?tab=terminal", [
      { id: "files", label: "Files", content: <p>Files panel</p> },
      { id: "terminal", label: "Terminal", content: <Terminal />, keepMounted: true },
    ]);
    fireEvent.click(screen.getByRole("tab", { name: "Files" }));
    expect(unmount).not.toHaveBeenCalled();
    expect(screen.getByText("Terminal panel")).not.toBeVisible();

    fireEvent.click(screen.getByRole("tab", { name: "Terminal" }));
    expect(screen.queryByText("Files panel")).not.toBeInTheDocument();
    expect(screen.getByText("Terminal panel")).toBeVisible();
  });
});
