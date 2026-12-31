import { useCallback, useState } from 'react';
import { commandSignature } from '@/hooks/use-command-replay';
import { type CommandRefusal, useReceiptCommand } from '@/hooks/use-receipt-command';
import type { AssayReaderOptions, SpecifiedSchemaUpload } from '@/lib/api/endpoints/source-files';
import {
  type AmbrUploadOptions,
  type FileKind,
  type UploadFileKind,
  uploadAPI,
} from '@/lib/api/endpoints/upload';
import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import type { FileUploadOutcome } from '@/lib/api/upload-outcome';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import { ambrRefusalText } from '../lib/ambr-refusals';
import { fileIdentity, REJECTION_MESSAGES } from '../lib/upload-destination';

const PROFILE_REFUSALS: Readonly<Record<string, string>> = {
  source_profile_series_review_required:
    'Review the selected columns and approve a revision for this file.',
  source_profile_name_taken: 'A profile with this name exists. Choose another name.',
  preview_digest_mismatch: 'The file reads differently now. Check the readings and approve again.',
  source_profile_preview_refused: 'The file is refused under this layout.',
  source_profile_rules_stale:
    'A metric or unit these channel rules name has changed in the catalog. Review the rules again.',
  source_profile_revision_decided: 'This revision has already been decided. Check profile history.',
  source_profile_revision_superseded: 'A newer revision is approved. Check profile history.',
  source_profile_revision_not_approved: 'This profile revision is not approved.',
  source_profile_retired: 'This profile is retired.',
  source_profile_example_mismatch: 'This file is not the example the revision was proposed on.',
  session_credential_required: 'Only a person signed in on their own session approves a profile.',
  channel_rule_invalid: 'A chosen metric or unit is no longer in the catalog.',
  precondition_failed: 'The profile changed while you reviewed it. Approve again.',
};

const MESSAGES: Readonly<Record<string, string>> = { ...REJECTION_MESSAGES, ...PROFILE_REFUSALS };

type StagedUploadFields =
  | { source_profile_revision_id: string }
  | { specified_schema: SpecifiedSchemaUpload }
  | { ambr_options: AmbrUploadOptions }
  | { assay_reader: AssayReaderOptions; run_id?: string };

/** How a refused upload or profile command reads, logged under `operation`. */
export function uploadRefusal(operation: string, messages: Readonly<Record<string, string>> = {}) {
  return (failure: unknown): CommandRefusal | null => {
    logError(failure, { operation });
    if (isUnsentRequest(failure)) return { error: getApiErrorMessage(failure), retain: true };
    if (!isAPIError(failure) || failure.status >= 500) return null;
    const code = problemCode(failure.body);
    const message =
      ambrRefusalText(failure.body) ??
      (code && Object.hasOwn(messages, code)
        ? messages[code]
        : code && Object.hasOwn(MESSAGES, code)
          ? MESSAGES[code]
          : getApiErrorMessage(failure));
    return {
      error: message,
      conflict: code === 'preview_digest_mismatch',
      retain: code === 'command_busy' || failure.status === 429,
    };
  };
}

export const plainUploadRefusal = uploadRefusal('uploadFile');

/** Sends one plain upload at a time; a retry of the same file and fields replays its key. */
export function usePlainUpload(runId?: string) {
  const [failedFile, setFailedFile] = useState<string | null>(null);
  const { run, error, conflict } = useReceiptCommand<FileUploadOutcome>({
    invalidate: [],
    refusal: plainUploadRefusal,
    independentAttempts: true,
  });

  function upload(file: File, fileKind: UploadFileKind, timezone: string) {
    setFailedFile(file.name);
    const signature = commandSignature('uploads.create', [
      fileIdentity(file),
      fileKind,
      timezone,
      runId,
    ]);
    return run(signature, (key) => {
      const formData = new FormData();
      formData.append('file', file);
      if (runId) formData.set('run_id', runId);
      formData.append('timezone', timezone);
      formData.append('file_kind', fileKind);
      return uploadAPI.plain(formData, key);
    });
  }

  function uploadStaged(
    file: File,
    stagedId: string,
    fileKind: UploadFileKind,
    timezone: string,
    fields: StagedUploadFields
  ) {
    setFailedFile(file.name);
    const signature = commandSignature('uploads.promote', [
      stagedId,
      fileKind,
      timezone,
      fields,
      runId,
    ]);
    return run(signature, (key) => {
      const formData = new FormData();
      formData.append('staged_file_id', stagedId);
      if (timezone) formData.append('timezone', timezone);
      formData.append('file_kind', fileKind);
      for (const [name, value] of Object.entries(fields)) {
        formData.append(name, typeof value === 'string' ? value : JSON.stringify(value));
      }
      if (runId) formData.set('run_id', runId);
      return uploadAPI.plain(formData, key);
    });
  }

  const promote = (
    file: File,
    stagedId: string,
    revisionId: string,
    fileKind: FileKind,
    timezone: string
  ) => uploadStaged(file, stagedId, fileKind, timezone, { source_profile_revision_id: revisionId });

  const dismiss = useCallback(() => setFailedFile(null), []);

  return {
    error: error && failedFile ? `Failed to upload ${failedFile}: ${error}` : null,
    previewConflict: conflict && failedFile !== null,
    dismiss,
    upload,
    uploadStaged,
    promote,
  };
}
