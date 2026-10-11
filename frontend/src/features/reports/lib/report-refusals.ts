import { isAPIError } from '@/lib/api/errors';
import { problemCode, SHARED_REFUSALS } from '@/lib/api/problem';

export const REPORT_REFUSALS: Record<string, string> = {
  ...SHARED_REFUSALS,
  publication_inputs_changed:
    'The data changed after you opened this dialog. Nothing was published. Reload the board and review every item again.',
  publication_item_empty:
    'A timeseries item has no retained points, or a KPI has no eligible result. Nothing was published. Prepare evidence with a result before publishing.',
  publication_items_incoherent:
    'Items consume different revisions of a shared run, experiment, response specification or catalogue. Nothing was published. Refresh the affected evidence and review it together.',
  publication_source_unverified:
    'A source file has no checksum, so it cannot be verified. Nothing was published.',
  human_publisher_required:
    'Only a person using their own scientist session can publish. Service and delegated credentials cannot publish.',
  capability_unavailable:
    'Reports are not available in this workspace. This server has the capability switched off.',
  publication_pin_mismatch:
    'The items on this board no longer match what you reviewed. Reload the board and review it again.',
  publication_artifact_archived: 'An artifact on this board is archived. Nothing was published.',
  publication_definition_not_current:
    'An item was saved from an older definition. Save it from the current definition before publishing.',
  publication_item_unsupported:
    'This version of fermPlot cannot display an item on this board. Nothing was published. Remove that item or save it again.',
  publication_citation_unresolved:
    'A narrative cites evidence that does not match the item on this board. Rebind and review the narrative before publishing.',
  publication_too_large:
    'This report exceeds a publication limit: 24 chart panels, 96,000 retained points or 16 MiB of data. Reduce the selection before publishing.',
  publication_board_not_document:
    'Only a document board can be published. Save the board in document mode first.',
  board_archived: 'This board is archived and cannot be published.',
  precondition_failed:
    'This board changed since it was reviewed. Nothing was published. Reload the board and review it again.',
  invalid_publication_request: 'This review is not one the server accepts. Nothing was published.',
  export_unavailable:
    'Export is unavailable because no healthy compatible export worker is available. Try again later.',
  export_human_session_required:
    'Only a person using their own technician session can request an export. Service and delegated credentials cannot enqueue exports.',
  export_not_ready:
    'The export file is not ready. Wait for the export to succeed before downloading.',
  workspace_permission_denied: 'Your workspace role does not permit this command.',
};
export function reportRefusalCode(error: unknown): string | null {
  if (!isAPIError(error)) return null;
  if (error.status === 404) return 'not_found';
  if (error.status === 412) return 'precondition_failed';
  return problemCode(error.body);
}
export function reportRefusal(error: unknown): string {
  const code = reportRefusalCode(error);
  return code && REPORT_REFUSALS[code]
    ? REPORT_REFUSALS[code]
    : 'The report command could not be completed.';
}
