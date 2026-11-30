'use client';

import { useCallback, useState } from 'react';
import { commandSignature } from '@/hooks/use-command-replay';
import { type CommandRefusal, useReceiptCommand } from '@/hooks/use-receipt-command';
import { type AmbrUploadOptions, type UploadFileKind, uploadAPI } from '@/lib/api/endpoints/upload';
import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import type { FileUploadOutcome } from '@/lib/api/upload-outcome';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import type { FileKind } from '@/lib/validation/file-upload.schema';
import { ambrRefusalText } from '../lib/ambr-refusals';
import { fileIdentity, REJECTION_MESSAGES } from '../lib/upload-destination';

const PROFILE_REFUSALS: Readonly<Record<string, string>> = {
  source_profile_name_taken: 'A profile with this name exists. Choose another name.',
  preview_digest_mismatch: 'The file reads differently now. Check the readings and approve again.',
  source_profile_preview_refused: 'The file is refused under this layout.',
  source_profile_rules_stale:
    'A metric or unit these channel rules name has changed in the catalog. Review the rules again.',
  source_profile_revision_not_approved: 'This profile revision is not approved.',
  source_profile_retired: 'This profile is retired.',
  source_profile_example_mismatch: 'This file is not the example the revision was proposed on.',
  session_credential_required: 'Only a person signed in on their own session approves a profile.',
  channel_rule_invalid: 'A chosen metric or unit is no longer in the catalog.',
  precondition_failed: 'The profile changed while you reviewed it. Approve again.',
};

const MESSAGES: Readonly<Record<string, string>> = { ...REJECTION_MESSAGES, ...PROFILE_REFUSALS };

/** How a refused upload or profile command reads, logged under `operation`. */
export function uploadRefusal(operation: string) {
  return (failure: unknown): CommandRefusal | null => {
    logError(failure, { operation });
    if (isUnsentRequest(failure)) return { error: getApiErrorMessage(failure), retain: true };
    if (!isAPIError(failure) || failure.status >= 500) return null;
    const code = problemCode(failure.body);
    const message =
      ambrRefusalText(failure.body) ??
      (code && Object.hasOwn(MESSAGES, code) ? MESSAGES[code] : getApiErrorMessage(failure));
    return { error: message, retain: code === 'command_busy' || failure.status === 429 };
  };
}

export const plainUploadRefusal = uploadRefusal('uploadFile');

/** Sends one plain upload at a time; a retry of the same file and fields replays its key. */
export function usePlainUpload() {
  const [failedFile, setFailedFile] = useState<string | null>(null);
  const { run, error } = useReceiptCommand<FileUploadOutcome>({
    invalidate: [],
    refusal: plainUploadRefusal,
  });

  function upload(
    file: File,
    fileKind: UploadFileKind,
    timezone: string,
    ambrOptions: AmbrUploadOptions | null = null
  ) {
    setFailedFile(file.name);
    const signature = commandSignature('uploads.create', [
      fileIdentity(file),
      fileKind,
      timezone,
      ambrOptions,
    ]);
    return run(signature, (key) => {
      const formData = new FormData();
      formData.append('file', file);
      formData.append('timezone', timezone);
      formData.append('file_kind', fileKind);
      if (ambrOptions) formData.append('ambr_options', JSON.stringify(ambrOptions));
      return uploadAPI.plain(formData, key);
    });
  }

  function promote(
    file: File,
    stagedId: string,
    revisionId: string,
    fileKind: FileKind,
    timezone: string
  ) {
    setFailedFile(file.name);
    const signature = commandSignature('uploads.promote', [
      stagedId,
      revisionId,
      fileKind,
      timezone,
    ]);
    return run(signature, (key) => {
      const formData = new FormData();
      formData.append('staged_file_id', stagedId);
      formData.append('source_profile_revision_id', revisionId);
      if (timezone) formData.append('timezone', timezone);
      formData.append('file_kind', fileKind);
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
