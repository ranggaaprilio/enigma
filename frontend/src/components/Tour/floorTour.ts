import type { TourStep } from "./Tour";

/**
 * Plan 14 E6: the Floor page's tour, five steps. Targets carry `data-tour`; a target that is not
 * on screen (a closed panel, a hidden tab, no review strip yet) leaves its step in the middle.
 */
export const FLOOR_TOUR: readonly TourStep[] = [
  {
    targets: ['[data-tour="work"]'],
    title: "Your work",
    body: "Every conversation, planned workflow and setup run in this workspace. Pick one to see its activity.",
  },
  {
    targets: ['[data-tour="composer"]', '[data-tour="new-work"]'],
    title: "New work, two modes",
    body: "Quick starts the agent now, for a small, clear change. Planned has it write a spec, a plan and tasks, and you approve each before any code is written.",
  },
  {
    targets: ['[data-tour="floor"]'],
    title: "The Floor",
    body: "One station per role. A station shows whether its role is working or waiting; select it to see that role's run. Hide floor closes it to a rail.",
  },
  {
    targets: ['[data-tour="detail"]'],
    title: "Activity, Evidence, Preview",
    body: "The selected work's thread or phases, what Enigma recorded while checking it, and the running app.",
  },
  {
    targets: ['[data-tour="review"]', '[data-tour="page"]'],
    title: "Needs your review",
    body: "When a gate waits for your decision it appears in a strip above the Floor, and the work says Needs you. Nothing waits yet, so there is no strip.",
  },
];
