import type { SpecPhaseName } from "../../lib/api";

export const PHASE_ORDER: SpecPhaseName[] = [
  "constitution",
  "specify",
  "clarify",
  "plan",
  "analyze",
  "tasks",
  "implement",
];

export const PHASE_LABELS: Record<SpecPhaseName, string> = {
  constitution: "Constitution",
  specify: "Specify",
  clarify: "Clarify",
  plan: "Plan",
  analyze: "Analyze",
  tasks: "Tasks",
  implement: "Implement",
};

// Mirror of the server-side prerequisites (the gate is enforced in the service layer;
// this only drives which Run buttons are enabled in the UI).
export const PREREQUISITES: Record<SpecPhaseName, SpecPhaseName[]> = {
  constitution: [],
  specify: [],
  clarify: ["specify"],
  plan: ["specify"],
  analyze: ["plan"],
  tasks: ["plan"],
  implement: ["plan", "tasks"],
};

export const ACTIVE_WORKFLOW_STATUSES = new Set(["pending", "running"]);

// Phases that produce more than one artifact file (Spec Kit's plan design set). These render a
// file selector; every other phase shows its single artifact.
export const MULTI_ARTIFACT_PHASES = new Set<SpecPhaseName>(["plan"]);

export function isPhaseName(value: string | null): value is SpecPhaseName {
  return value !== null && (PHASE_ORDER as string[]).includes(value);
}
