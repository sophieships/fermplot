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
import { importText } from '@/lib/import-message';
import { ambrRefusalText } from '../lib/ambr-refusals';
import { fileIdentity } from '../lib/upload-destination';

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
    if (!isAPIError(failure)) return null;
    const code = problemCode(failure.body);
    if (code === 'source_preview_pending') return { error: importText(code), retain: true };
    if (failure.status >= 500) return null;
    const message =
      ambrRefusalText(failure.body) ??
      (code && Object.hasOwn(messages, code)
        ? messages[code]
        : code
          ? importText(code)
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
    file: Pick<File, 'name'>,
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
    file: Pick<File, 'name'>,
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
