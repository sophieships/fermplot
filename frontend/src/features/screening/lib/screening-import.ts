import { isAPIError, isNetworkError, isTimeoutError, isValidationError } from '@/lib/api/errors';
import type {
  ScreeningBatch,
  ScreeningMapping,
  ScreeningMode,
  ScreeningPreview,
} from '@/lib/validation/screening.schema';

export const SCREENING_MODE_LABEL: Record<ScreeningMode, string> = {
  'culture_endpoint:v1': 'Culture endpoint',
  'sample_assay:v1': 'Sample assay',
};

export const SCREENING_MODE_MEANING: Record<ScreeningMode, string> = {
  'culture_endpoint:v1':
    'One row is one declared culture execution in a planned, unbound well, with one endpoint sample. Publication creates a run per row and binds the planned unit.',
  'sample_assay:v1':
    'One row is one technical assay acquisition of an existing sample in an existing run. Publication creates no run and no condition.',
};

/** The request identity a key belongs to; a changed part needs a new key. */
export interface ScreeningPreviewRequest {
  file: File;
  mapping: ScreeningMapping;
}

export function newIdempotencyKey(): string {
  return `ui-${crypto.randomUUID()}`;
}

export function previewFormData(request: ScreeningPreviewRequest): FormData {
  const form = new FormData();
  form.append('file', request.file);
  form.append('mapping', JSON.stringify(request.mapping));
  return form;
}

export function commitBody(preview: ScreeningPreview) {
  return {
    mode: preview.mode,
    manifest_digest: preview.manifest_digest,
    expected_record_revision: preview.expected_record_revision,
    expected_context_revision: preview.expected_context_revision,
  };
}

export type CommitBlock =
  | { kind: 'nothing_to_commit' }
  | { kind: 'problems'; total: number }
  | { kind: 'expired' }
  | { kind: 'already'; state: ScreeningPreview['state'] }
  | null;

/**
 * Why this preview cannot be committed, decided from the preview the server returned rather
 * than from a local re-reading of the file.
 */
export function commitBlock(preview: ScreeningPreview, now: number): CommitBlock {
  if (preview.batch_id === null) return { kind: 'nothing_to_commit' };
  if (preview.problem_total > 0) return { kind: 'problems', total: preview.problem_total };
  if (preview.expires_at !== null && Date.parse(preview.expires_at) <= now)
    return { kind: 'expired' };
  if (preview.state !== 'previewed') return { kind: 'already', state: preview.state };
  return null;
}

export function commitBlockMessage(block: NonNullable<CommitBlock>): string {
  switch (block.kind) {
    case 'nothing_to_commit':
      return 'This file yielded no importable row, so there is nothing to commit.';
    case 'problems':
      return `${block.total.toLocaleString('en-GB')} ${block.total === 1 ? 'problem blocks' : 'problems block'} this import. An import is all or nothing: fix the file or the mapping and preview it again.`;
    case 'expired':
      return 'This preview expired. Preview the same file again to revalidate it against the study as it stands now.';
    case 'already':
      return `This batch is already ${block.state}. A repeat commit never appends a second set of rows.`;
  }
}

export type ScreeningFailure =
  | { kind: 'denied' }
  | { kind: 'stale'; currentRevision: string | null }
  | { kind: 'busy' }
  | { kind: 'rejected'; message: string }
  | { kind: 'uncertain'; reason: 'network' | 'response' };

const REFUSALS: Record<string, string> = {
  capability_unavailable: 'Screening imports are not enabled in this deployment.',
  screening_human_session_required:
    'A screening import is reviewed by a person: an API key or service identity cannot preview or commit one.',
  screening_file_too_large: 'This file is over the 16 MiB screening import limit.',
  screening_file_empty: 'This file has no bytes to read.',
  screening_filename_invalid: 'This file name cannot be retained. Rename the file and retry.',
  screening_mapping_too_large: 'This mapping is too large to send. Map fewer columns.',
  invalid_screening_mapping: 'The mapping was refused. Review the mode and the mapped columns.',
  screening_import_has_problems:
    'The preview still carries problems. An import is all or nothing; nothing was written.',
  screening_preview_expired:
    'This preview expired. Preview the same file again before committing it.',
  manifest_digest_mismatch:
    'The file or the mapping changed since this preview. Preview it again and commit that preview.',
  mode_mismatch: 'This commit names a different mode than the batch it admits.',
  retained_source_changed: 'The retained file no longer matches the preview. Preview it again.',
  retained_source_missing: 'The retained file is gone. Preview the file again.',
  screening_import_running: 'This batch is already publishing. Watch its status rather than committing again.',
  experiment_not_editable: 'This study is completed or archived and takes no import.',
  idempotency_key_mismatch:
    'This commit no longer matches the one first sent. Preview the file again.',
  precondition_required: 'The study revision was not sent. Preview the file again.',
  scientific_catalogue_changed:
    'The metric catalogue changed while this commit was admitted. Preview the file again.',
};

export const SCREENING_FAILURE_CODE: Record<string, string> = {
  targets_changed:
    'A target well or sample changed between the preview and publication. Nothing was written.',
  manifest_changed: 'The admitted manifest no longer matches the retained file.',
  mapping_changed: 'The mapping no longer matches the admitted batch.',
  retained_source_changed: 'The retained file changed after the commit was admitted.',
  retained_source_missing: 'The retained file is gone.',
  experiment_revision_changed: 'The study changed after the commit was admitted.',
  experiment_not_editable: 'The study stopped being editable before publication.',
  authority_revoked: 'The importing credential lost authority over this workspace.',
  catalogue_changed: 'The metric catalogue changed during publication.',
  item_count_mismatch: 'The retained file no longer holds the admitted rows.',
  source_already_published: 'These rows were already published by another batch.',
  attempt_fenced: 'Another worker claimed this batch.',
  batch_not_admitted: 'This batch was not in a publishable state.',
  attempts_exhausted: 'Publication was attempted three times and stopped.',
};

function refusalCode(body: unknown): string | null {
  if (!body || typeof body !== 'object') return null;
  const detail = (body as { detail?: unknown }).detail;
  if (!detail || typeof detail !== 'object') return null;
  const code = (detail as { code?: unknown }).code;
  return typeof code === 'string' ? code : null;
}

function currentRevision(body: unknown): string | null {
  if (!body || typeof body !== 'object') return null;
  const detail = (body as { detail?: unknown }).detail;
  if (!detail || typeof detail !== 'object') return null;
  const revision = (detail as { current_record_revision?: unknown }).current_record_revision;
  return typeof revision === 'string' ? revision : null;
}

/**
 * Only a decoded 4xx is a decision. A transport failure or an undecodable response may sit on
 * top of an admitted commit, so the request and its key stay for an exact replay.
 */
export function classifyScreeningFailure(error: unknown): ScreeningFailure {
  if (isNetworkError(error) || isTimeoutError(error))
    return { kind: 'uncertain', reason: 'network' };
  if (isValidationError(error) || !isAPIError(error)) return { kind: 'uncertain', reason: 'response' };
  if ([401, 403, 404].includes(error.status)) return { kind: 'denied' };
  if (error.status >= 500) return { kind: 'uncertain', reason: 'network' };
  const code = refusalCode(error.body);
  if (error.status === 412) return { kind: 'stale', currentRevision: currentRevision(error.body) };
  if (code === 'command_busy') return { kind: 'busy' };
  if (error.status === 429)
    return { kind: 'rejected', message: 'Too many import requests. Wait, then retry.' };
  if (code && code in REFUSALS) return { kind: 'rejected', message: REFUSALS[code] };
  return {
    kind: 'rejected',
    message: 'The server refused this import request. Preview the file again.',
  };
}

const TERMINAL_BATCH_STATES: readonly ScreeningBatch['state'][] = ['published', 'failed'];

export function isTerminal(batch: ScreeningBatch): boolean {
  return TERMINAL_BATCH_STATES.includes(batch.state);
}


export function previewFailureMessage(failure: ScreeningFailure): string {
  switch (failure.kind) {
    case 'denied':
      return 'Preview access is unavailable. Retry the preview after access is restored.';
    case 'stale':
      return 'The study changed while previewing. Retry the preview against its current revision.';
    case 'busy':
      return 'Another command is running on this study. Retry the preview in a moment.';
    case 'rejected':
      return `${failure.message} Review the file and mapping, then retry the preview.`;
    case 'uncertain':
      return 'The preview could not be verified. Retry the preview before reviewing or committing it.';
  }
}
