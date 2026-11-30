'use client';

import { skipToken, useQuery } from '@tanstack/react-query';
import { useEffect, useRef } from 'react';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { type StagedSourceFileReceipt, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { isAPIError } from '@/lib/api/errors';
import { getApiErrorMessage } from '@/lib/error-utils';
import { useCurrentUser } from '@/providers/auth-provider';
import { ambrRefusalText } from '../lib/ambr-refusals';
import { fileIdentity } from '../lib/upload-destination';
import { plainUploadRefusal } from './use-plain-upload';

function readError(failure: unknown): string {
  return (
    (isAPIError(failure) ? ambrRefusalText(failure.body) : null) ?? getApiErrorMessage(failure)
  );
}

/** Stages a station ZIP once and reads the channels an upload of it can name. */
export function useStationChannels(file: File) {
  const { scopeKey } = useCurrentUser();
  const stage = useReceiptCommand<StagedSourceFileReceipt>({
    invalidate: [],
    refusal: plainUploadRefusal,
  });
  const stagedId = stage.receipt?.result.id ?? null;
  const staged = useRef(false);
  const { run } = stage;

  useEffect(() => {
    if (staged.current) return;
    staged.current = true;
    void run(commandSignature('source_files.stage', [fileIdentity(file)]), (key) =>
      sourceFilesAPI.stage(file, key)
    );
  }, [file, run]);

  const channels = useQuery({
    queryKey: ['source-file-ambr-channels', scopeKey, stagedId],
    queryFn:
      stagedId === null
        ? skipToken
        : ({ signal }) => sourceFilesAPI.ambrChannels(stagedId, { signal }),
    staleTime: Number.POSITIVE_INFINITY,
    retry: false,
  });

  return {
    stagedId,
    channels: channels.data?.channels ?? null,
    reading: stage.busy || channels.isFetching,
    error: stage.error ?? (channels.error ? readError(channels.error) : null),
  };
}
