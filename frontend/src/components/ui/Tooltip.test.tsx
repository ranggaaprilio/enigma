import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { InfoTip } from "./InfoTip";
import { Tooltip } from "./Tooltip";
import { GLOSSARY } from "../../lib/glossary";

afterEach(() => {
  vi.useRealTimers();
});

function renderTip(props: Partial<Parameters<typeof Tooltip>[0]> = {}) {
  render(
    <>
      <Tooltip content="Merge main into the branch" {...props}>
        <button type="button">Update</button>
      </Tooltip>
      <button type="button">Elsewhere</button>
    </>,
  );
  return screen.getByRole("button", { name: "Update" });
}

describe("Tooltip", () => {
  it("describes its trigger even while closed", () => {
    const trigger = renderTip();
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    expect(trigger).toHaveAccessibleDescription("Merge main into the branch");
  });

  it("shows on keyboard focus and hides on blur", () => {
    const trigger = renderTip();
    act(() => trigger.focus());
    expect(screen.getByRole("tooltip")).toHaveTextContent("Merge main into the branch");
    act(() => screen.getByRole("button", { name: "Elsewhere" }).focus());
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });

  it("hides on Escape and stays hidden until focus comes back", () => {
    const trigger = renderTip();
    act(() => trigger.focus());
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    act(() => screen.getByRole("button", { name: "Elsewhere" }).focus());
    act(() => trigger.focus());
    expect(screen.getByRole("tooltip")).toBeInTheDocument();
  });

  it("shows on hover after a delay and stays while the bubble is hovered", () => {
    vi.useFakeTimers();
    const trigger = renderTip();
    fireEvent.pointerOver(trigger);
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    act(() => void vi.advanceTimersByTime(300));
    const bubble = screen.getByRole("tooltip");

    fireEvent.pointerOut(trigger, { relatedTarget: bubble });
    fireEvent.pointerOver(bubble, { relatedTarget: trigger });
    act(() => void vi.advanceTimersByTime(500));
    expect(screen.getByRole("tooltip")).toBeInTheDocument();

    fireEvent.pointerOut(bubble, { relatedTarget: document.body });
    act(() => void vi.advanceTimersByTime(500));
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });

  it("does not open when the pointer leaves before the delay", () => {
    vi.useFakeTimers();
    const trigger = renderTip();
    fireEvent.pointerOver(trigger);
    fireEvent.pointerOut(trigger, { relatedTarget: document.body });
    act(() => void vi.advanceTimersByTime(1000));
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });

  it("hides a bubble that repeats the trigger's name from assistive technology", () => {
    render(
      <Tooltip content="Delete command" describe={false}>
        <button type="button" aria-label="Delete command">
          x
        </button>
      </Tooltip>,
    );
    const trigger = screen.getByRole("button", { name: "Delete command" });
    expect(trigger).not.toHaveAttribute("aria-describedby");
    act(() => trigger.focus());
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    expect(screen.getByText("Delete command")).toBeVisible();
  });

  it("keeps an existing aria-describedby", () => {
    render(
      <>
        <p id="hint">Existing hint</p>
        <Tooltip content="Extra">
          <button type="button" aria-describedby="hint">
            Go
          </button>
        </Tooltip>
      </>,
    );
    expect(screen.getByRole("button", { name: "Go" })).toHaveAccessibleDescription(
      "Existing hint Extra",
    );
  });
});

describe("InfoTip", () => {
  it("explains a glossary term", () => {
    render(<InfoTip term="Setup proof" />);
    const button = screen.getByRole("button", { name: "What is setup proof?" });
    expect(button).toHaveAccessibleDescription(GLOSSARY["Setup proof"]);
  });

  it("pins open on click and closes on a click outside", () => {
    render(
      <>
        <InfoTip term="Probe" />
        <p>Outside</p>
      </>,
    );
    const button = screen.getByRole("button", { name: "What is probe?" });
    fireEvent.click(button);
    expect(screen.getByRole("tooltip")).toHaveTextContent(GLOSSARY.Probe);
    fireEvent.pointerOut(button, { relatedTarget: document.body });
    expect(screen.getByRole("tooltip")).toBeInTheDocument();
    fireEvent.pointerDown(screen.getByText("Outside"));
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });

  it("closes on a second click", () => {
    render(<InfoTip term="Probe" />);
    const button = screen.getByRole("button", { name: "What is probe?" });
    fireEvent.click(button);
    fireEvent.click(button);
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });
});
