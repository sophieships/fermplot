import { z } from 'zod';
import { isAPIError } from '@/lib/api/errors';

export const REPORT_REFUSALS: Record<string, string> = {
  publication_inputs_changed:
    'The inputs changed after review. Nothing was published. Reload the board and re-review every item before publishing again.',
  publication_item_empty:
    'A timeseries item has no retained points, or a KPI has no eligible result. Nothing was published. Prepare evidence with a result before publishing.',
  publication_items_incoherent:
    'Items consume different revisions of a shared run, study, response specification or catalogue. Nothing was published. Refresh the affected evidence and review it together.',
  publication_source_unverified:
    'A source has no retained checksum, so the edition cannot pin verifiable source evidence. Nothing was published.',
  human_publisher_required:
    'Only a person using their own scientist session can publish. Service and delegated credentials cannot publish.',
  capability_unavailable:
    'Reports are not available in this workspace. This server has the capability switched off.',
  publication_pin_mismatch:
    'The reviewed pins no longer match every item on this board. Reload the board and re-review the exact pins.',
  publication_artifact_archived: 'An artifact on this board is archived. Nothing was published.',
  publication_definition_not_current:
    'An item pins an older definition. Review evidence from the current definition before publishing.',
  publication_item_unsupported:
    'An item has an unsupported payload or renderer. Its evidence is retained, but it cannot be published.',
  publication_citation_unresolved:
    'A narrative citation does not match the evidence this edition would pin. Rebind and review the narrative before publishing.',
  publication_too_large:
    'This edition exceeds a publication limit: 24 chart panels, 96,000 retained points or 16 MiB of frozen payload. Reduce the selection before publishing.',
  publication_board_not_document:
    'Only a document board can be published. Save the board in document mode first.',
  board_archived: 'This board is archived and cannot be published.',
  precondition_required:
    'The board revision was not sent. Reload the board and review it before publishing.',
  precondition_failed:
    'This board changed since it was reviewed. Nothing was published. Reload the board and re-review it.',
  invalid_publication_request: 'This review is not one the server accepts. Nothing was published.',
  export_unavailable:
    'Export is unavailable because no healthy compatible export worker is available. Try again later.',
  export_human_session_required:
    'Only a person using their own technician session can request an export. Service and delegated credentials cannot enqueue exports.',
  export_not_ready:
    'The export file is not ready. Wait for the export to succeed before downloading.',
  workspace_permission_denied: 'Your workspace role does not permit this command.',
  idempotency_key_mismatch:
    'This command key was already used for a different request. Reload and review before trying again.',
  command_busy: 'This command is still running. Try again in a moment.',
  not_found: 'This report or its evidence is not visible in this workspace.',
};
const ProblemSchema = z.object({ detail: z.object({ code: z.string() }) });
export function reportRefusalCode(error: unknown): string | null {
  if (!isAPIError(error)) return null;
  if (error.status === 404) return 'not_found';
  if (error.status === 412) return 'precondition_failed';
  const problem = ProblemSchema.safeParse(error.body);
  return problem.success ? problem.data.detail.code : null;
}
export function reportRefusal(error: unknown): string {
  const code = reportRefusalCode(error);
  return code && REPORT_REFUSALS[code]
    ? REPORT_REFUSALS[code]
    : 'The report command could not be completed.';
}
