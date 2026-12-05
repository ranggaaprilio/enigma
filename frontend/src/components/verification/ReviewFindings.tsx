const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export type ReviewFinding = {
  severity: "blocking" | "advisory";
  file: string;
  line: number | null;
  summary: string;
};

/** The findings of a `review` evidence's `detail.findings` (Plan 12 C5). `detail` is free-form
 * JSON, so a row that is not a finding is dropped. */
export function parseReviewFindings(value: unknown): ReviewFinding[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item): ReviewFinding[] => {
    if (typeof item !== "object" || item === null) return [];
    const row = item as Record<string, unknown>;
    if (row.severity !== "blocking" && row.severity !== "advisory") return [];
    if (typeof row.file !== "string" || typeof row.summary !== "string") return [];
    return [
      {
        severity: row.severity,
        file: row.file,
        line: typeof row.line === "number" ? row.line : null,
        summary: row.summary,
      },
    ];
  });
}

/** The reviewer run of a `review` evidence (`detail.agent_run_id`); only a UUID becomes a link. */
export function reviewerRunId(value: unknown): string | null {
  return typeof value === "string" && UUID_RE.test(value) ? value : null;
}

/** What the reviewer role reported. Every field is text a model wrote after reading the
 * repository: it is only ever rendered as text. */
export function ReviewFindings({ findings }: { findings: ReviewFinding[] }) {
  if (findings.length === 0) return <p>The reviewer reported no findings.</p>;
  const blocking = findings.filter((finding) => finding.severity === "blocking").length;
  return (
    <div>
      <p>
        {blocking} blocking, {findings.length - blocking} advisory
      </p>
      <ul className="mt-2 space-y-2">
        {findings.map((finding, index) => (
          <li key={index} className="rounded-md bg-panel p-2">
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                  finding.severity === "blocking"
                    ? "bg-[#fff5f2] text-danger"
                    : "bg-white text-ink/70 ring-1 ring-line"
                }`}
              >
                {finding.severity === "blocking" ? "Blocking" : "Advisory"}
              </span>
              <code className="break-all font-mono text-xs">
                {finding.file}
                {finding.line !== null && `:${finding.line}`}
              </code>
            </div>
            <p className="mt-1 break-words text-ink/85">{finding.summary}</p>
          </li>
        ))}
      </ul>
    </div>
  );
}
