/**
 * Labels a preview URL so nobody pastes it into a config file: the capability URL rotates
 * roughly hourly (`PreviewService._proxy_url`'s renewal window). It is the only URL form since
 * Plan 10 A7 removed stable preview aliases; for server-side calls use
 * `${ENIGMA_SERVICE_URL:<service>}`.
 */
export function PreviewUrlLabel() {
  return (
    <span className="inline-flex items-center rounded-full border border-warn/30 bg-[#fffbf0] px-2 py-0.5 text-xs font-medium text-warn">
      Temporary link — rotates hourly
    </span>
  );
}
