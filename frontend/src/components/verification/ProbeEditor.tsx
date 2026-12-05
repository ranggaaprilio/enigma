import { Plus, X } from "lucide-react";

import {
  MAX_VERIFICATION_PROBES,
  VERIFICATION_PROBE_METHODS,
  type VerificationProbe,
  type VerificationProbeMethod,
} from "../../lib/api";

/** One editor row. The status stays a string while it is being typed. `index` is kept for a
 * caller that edits an existing list (the Spec Kit QA card); rows added here have none. */
export type ProbeDraft = {
  method: VerificationProbeMethod;
  path: string;
  expectStatus: string;
  index?: number;
};

export function probesFromDrafts(drafts: ProbeDraft[]): VerificationProbe[] {
  return drafts.map((draft) => ({
    method: draft.method,
    path: draft.path.trim(),
    expect_status: Number(draft.expectStatus),
  }));
}

const fieldClass =
  "rounded-md border border-line bg-white px-2 py-1.5 text-sm focus:border-primary focus:outline-none";

/** Rows of method / path / expected status. Body, headers and JSON expectations are set through
 * the API. */
export function ProbeEditor({
  probes,
  onChange,
  legend = "API probes (optional)",
}: {
  probes: ProbeDraft[];
  onChange: (probes: ProbeDraft[]) => void;
  legend?: string;
}) {
  function update(index: number, patch: Partial<ProbeDraft>) {
    onChange(probes.map((probe, i) => (i === index ? { ...probe, ...patch } : probe)));
  }

  return (
    <fieldset className="space-y-2">
      <legend className="text-xs font-semibold text-ink/70">{legend}</legend>
      <p className="text-xs text-ink/55">
        Requests Enigma sends to the running app, on the observe port or the dev command's port.
      </p>
      {probes.map((probe, index) => (
        <div key={index} className="flex items-center gap-1.5">
          <select
            aria-label={`Probe ${index + 1} method`}
            className={fieldClass}
            value={probe.method}
            onChange={(e) => update(index, { method: e.target.value as VerificationProbeMethod })}
          >
            {VERIFICATION_PROBE_METHODS.map((method) => (
              <option key={method} value={method}>
                {method}
              </option>
            ))}
          </select>
          <input
            aria-label={`Probe ${index + 1} path`}
            className={`${fieldClass} min-w-0 flex-1 font-mono`}
            value={probe.path}
            onChange={(e) => update(index, { path: e.target.value })}
            placeholder="/health"
            pattern="/.*"
            title="A path starting with /"
            required
          />
          <input
            aria-label={`Probe ${index + 1} expected status`}
            className={`${fieldClass} w-20`}
            type="number"
            min={100}
            max={599}
            value={probe.expectStatus}
            onChange={(e) => update(index, { expectStatus: e.target.value })}
            required
          />
          <button
            type="button"
            aria-label={`Remove probe ${index + 1}`}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md text-ink/55 transition hover:bg-white hover:text-ink"
            onClick={() => onChange(probes.filter((_, i) => i !== index))}
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      ))}
      <button
        type="button"
        disabled={probes.length >= MAX_VERIFICATION_PROBES}
        className="flex items-center gap-1.5 text-xs font-semibold text-primary transition hover:text-primary-active disabled:cursor-not-allowed disabled:text-ink/40"
        onClick={() => onChange([...probes, { method: "GET", path: "", expectStatus: "200" }])}
      >
        <Plus className="h-3.5 w-3.5" aria-hidden="true" />
        Add probe
      </button>
    </fieldset>
  );
}
