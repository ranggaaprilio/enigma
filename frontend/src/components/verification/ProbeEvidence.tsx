import { Fragment } from "react";

import type { VerificationProbeResult } from "../../lib/api";

/** The probe rows of an observation evidence's `detail.probes`, or `null` when the evidence is
 * not a probes one. `detail` is free-form JSON, so a row that is not a probe is dropped. */
export function parseProbeResults(value: unknown): VerificationProbeResult[] | null {
  if (!Array.isArray(value)) return null;
  return value.flatMap((item): VerificationProbeResult[] => {
    if (typeof item !== "object" || item === null) return [];
    const row = item as Record<string, unknown>;
    if (typeof row.method !== "string" || typeof row.path !== "string") return [];
    if (typeof row.expect_status !== "number") return [];
    return [
      {
        method: row.method,
        path: row.path,
        expect_status: row.expect_status,
        status: typeof row.status === "number" ? row.status : null,
        passed: row.passed === true,
        response_excerpt:
          typeof row.response_excerpt === "string" ? row.response_excerpt : undefined,
        error: typeof row.error === "string" ? row.error : undefined,
      },
    ];
  });
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const SOURCE_ROLES: Record<string, string> = { qa: "QA" };

export type ProbeSource = { label: string; agentRunId: string | null };

/** Who wrote the probes when it was not the person who started the run (`detail.probes_source`,
 * Plan 12 C4a), or `null`. Only a known role is named, and only a UUID becomes a link. */
export function parseProbeSource(value: unknown): ProbeSource | null {
  if (typeof value !== "object" || value === null) return null;
  const row = value as Record<string, unknown>;
  const label = typeof row.role === "string" ? SOURCE_ROLES[row.role] : undefined;
  if (!label) return null;
  const runId = typeof row.agent_run_id === "string" ? row.agent_run_id : "";
  return { label, agentRunId: UUID_RE.test(runId) ? runId : null };
}

/** What Enigma asked the running app and what it answered. The excerpt is the tenant app's own
 * text: it is only ever rendered as text. */
export function ProbeEvidence({ probes }: { probes: VerificationProbeResult[] }) {
  return (
    <div className="overflow-x-auto rounded-md border border-line">
      <table aria-label="API probes" className="w-full text-left text-xs">
        <thead className="bg-panel text-ink/60">
          <tr>
            <th scope="col" className="px-2 py-1.5 font-semibold">Method</th>
            <th scope="col" className="px-2 py-1.5 font-semibold">Path</th>
            <th scope="col" className="px-2 py-1.5 font-semibold">Expected</th>
            <th scope="col" className="px-2 py-1.5 font-semibold">Got</th>
            <th scope="col" className="px-2 py-1.5 font-semibold">Result</th>
          </tr>
        </thead>
        <tbody>
          {probes.map((probe, index) => (
            <Fragment key={index}>
              <tr className="border-t border-line">
                <td className="px-2 py-1.5 font-mono">{probe.method}</td>
                <td className="max-w-[18rem] truncate px-2 py-1.5 font-mono" title={probe.path}>
                  {probe.path}
                </td>
                <td className="px-2 py-1.5 font-mono">{probe.expect_status}</td>
                <td className="px-2 py-1.5 font-mono">{probe.status ?? "no answer"}</td>
                <td className="px-2 py-1.5">
                  <span
                    className={`rounded-full px-2 py-0.5 font-semibold ${
                      probe.passed ? "bg-line text-signal" : "bg-[#fff5f2] text-danger"
                    }`}
                  >
                    {probe.passed ? "pass" : "fail"}
                  </span>
                </td>
              </tr>
              {(probe.error || probe.response_excerpt) && (
                <tr>
                  <td colSpan={5} className="px-2 pb-2">
                    {probe.error && <p className="text-danger">{probe.error}</p>}
                    {probe.response_excerpt && (
                      <details>
                        <summary className="cursor-pointer font-semibold text-ink/70">
                          Response
                        </summary>
                        <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap break-words rounded-md bg-panel p-2 font-mono">
                          {probe.response_excerpt}
                        </pre>
                      </details>
                    )}
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  );
}
