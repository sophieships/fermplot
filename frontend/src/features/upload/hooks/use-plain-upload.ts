'use client';

import { useCallback, useState } from 'react';
import { commandSignature } from '@/hooks/use-command-replay';
import { type CommandRefusal, useReceiptCommand } from '@/hooks/use-receipt-command';
import { uploadAPI } from '@/lib/api/endpoints/upload';
import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import type { FileKind, FileUploadOutcome } from '@/lib/validation/file-upload.schema';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import { fileIdentity, REJECTION_MESSAGES } from '../lib/upload-destination';

export function plainUploadRefusal(failure: unknown): CommandRefusal | null {
  logError(failure, { operation: 'uploadFile' });
  if (isUnsentRequest(failure)) return { error: getApiErrorMessage(failure), retain: true };
  if (!isAPIError(failure) || failure.status >= 500) return null;
  const code = problemCode(failure.body);
  const message =
    code && Object.hasOwn(REJECTION_MESSAGES, code)
      ? REJECTION_MESSAGES[code]
      : getApiErrorMessage(failure);
  return { error: message, retain: code === 'command_busy' };
}

/** Sends one plain upload at a time; a retry of the same file and fields replays its key. */
export function usePlainUpload() {
  const [failedFile, setFailedFile] = useState<string | null>(null);
  const { run, error } = useReceiptCommand<FileUploadOutcome>({
    invalidate: [],
    refusal: plainUploadRefusal,
  });

  function upload(file: File, fileKind: FileKind, timezone: string) {
    setFailedFile(file.name);
    const signature = commandSignature('uploads.create', [fileIdentity(file), fileKind, timezone]);
    return run(signature, (key) => {
      const formData = new FormData();
      formData.append('file', file);
      formData.append('timezone', timezone);
      formData.append('file_kind', fileKind);
      return uploadAPI.plain(formData, key);
    });
  }

  function promote(file: File, stagedId: string, profile: LayoutFields, timezone: string) {
    setFailedFile(file.name);
    const layout = JSON.stringify(profile);
    const signature = commandSignature('uploads.promote', [stagedId, layout, timezone]);
    return run(signature, (key) => {
      const formData = new FormData();
      formData.append('staged_file_id', stagedId);
      formData.append('layout_profile', layout);
      if (timezone) formData.append('timezone', timezone);
      formData.append('file_kind', profile.target === 'samples' ? 'assay' : 'timeseries');
      return uploadAPI.plain(formData, key);
    });
  }

  const dismiss = useCallback(() => setFailedFile(null), []);

  return {
    error: error && failedFile ? `Failed to upload ${failedFile}: ${error}` : null,
    dismiss,
    upload,
    promote,
  };
}
