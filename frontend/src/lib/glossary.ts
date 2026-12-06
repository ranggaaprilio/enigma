/**
 * Plan 14 E1: the one place Enigma's own terms are explained. `InfoTip` takes a key of this
 * record, so a term without an entry does not compile. One sentence each, for developers: git
 * and test vocabulary is not explained, only what Enigma means by a word.
 */
export const GLOSSARY = {
  Floor:
    "A live map of one conversation: which role is working, who asked whom for what, and where the work is in the loop.",
  Station: "One role on the Floor; it shows whether that role is idle, working or waiting.",
  Orchestrator:
    "Enigma's own code, not a model: it routes requests between roles and runs verification.",
  // Plan 14 E3: the roles, one per Floor station.
  Developer: "The agent you talk to: it reads and changes the code, and can ask the other roles for help.",
  DevOps:
    "Sets up what the code needs to run, such as a database or a toolchain, and proposes the commands for it.",
  QA: "Writes the API probes a change is checked with; the developer cannot change them.",
  Reviewer: "Reads a verified change and reports findings before a person decides; it never blocks you.",
  Architect: "Answers a design question with one written decision; only a person changes an approved plan.",
  Work: "One piece of work in this workspace: a quick conversation, a planned Spec Kit workflow or a setup run.",
  Quick: "The agent starts right away; best for a small, clear change.",
  Planned:
    "Spec Kit: the agent writes a spec, a plan and tasks, and you approve each one before any code is written.",
  Phase:
    "One step of a Spec Kit workflow; the agent runs it and the workflow stops for your review before the next one.",
  Gate: "A point where the loop stops until a person approves or rejects what the agents did.",
  Evidence:
    "What Enigma recorded while checking a change: test output, API probe results, a screenshot and review findings.",
  Probe:
    "An HTTP request Enigma sends to the running app, with the status (and optionally the body) it expects back.",
  "Setup run":
    "An agent run that installs what the repository needs and proposes its install, dev and test commands.",
  "Setup proof":
    "Enigma runs a setup run's proposed commands from a clean slate without the workspace's secrets; approving it enables them.",
  "Proposed command":
    "A command written by a setup run; it stays disabled until the owner approves the setup proof.",
  "Auto-verify":
    "Enigma tests every completed agent run with the workspace's test command and lets an agent fix failures.",
  "QA gate":
    "Before Spec Kit implement starts, the QA role writes API probes from the spec and you approve them.",
  "Review before gate":
    "A reviewer agent reads each verified change and reports findings before a person decides.",
  Request:
    "A message one role leaves for another, such as the developer asking DevOps for Redis; Enigma routes it and brings the answer back.",
  "Decision log":
    "decisions.md in a Spec Kit feature: the architect's written answers to design questions.",
  Worktree: "A separate checkout on its own branch, so work on one feature never touches another.",
  "App root":
    "The directory inside the repository where commands, the dev server and the terminal start.",
} as const satisfies Record<string, string>;

export type GlossaryTerm = keyof typeof GLOSSARY;
