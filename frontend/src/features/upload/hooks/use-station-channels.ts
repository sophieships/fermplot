import { skipToken, useQuery } from '@tanstack/react-query';
import { useCallback, useEffect, useRef } from 'react';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { type StagedSourceFileReceipt, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { isAPIError } from '@/lib/api/errors';
import { useCurrentUser } from '@/providers/auth-provider';
import { ambrRefusalText } from '../lib/ambr-refusals';
import { fileIdentity } from '../lib/upload-destination';
import { plainUploadRefusal } from './use-plain-upload';

/** Stages a station ZIP once and reads the channels an upload of it can name. */
export function useStationChannels(file: File) {
  const { scopeKey } = useCurrentUser();
  const stage = useReceiptCommand<StagedSourceFileReceipt>({
    invalidate: [],
    refusal: (failure) => {
      const refusal = plainUploadRefusal(failure);
      return refusal && { ...refusal, retain: true };
    },
    independentAttempts: true,
  });
  const stagedId = stage.receipt?.result.id ?? null;
  const started = useRef(false);
  const { run } = stage;
  const stageFile = useCallback(() => {
    void run(commandSignature('source_files.stage', [fileIdentity(file)]), (key) =>
      sourceFilesAPI.stage(file, key)
    );
  }, [file, run]);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    stageFile();
  }, [stageFile]);

  const channels = useQuery({
    queryKey: ['source-file-ambr-channels', scopeKey, stagedId],
    queryFn:
      stagedId === null
        ? skipToken
        : ({ signal }) => sourceFilesAPI.ambrChannels(stagedId, { signal }),
    staleTime: Number.POSITIVE_INFINITY,
    retry: false,
  });

  const refusal = isAPIError(channels.error) ? ambrRefusalText(channels.error.body) : null;
  return {
    stagedId,
    channels: channels.data?.channels ?? null,
    reading: stage.busy || channels.isFetching,
    stageError: stage.error,
    retryStage: stageFile,
    error: refusal,
    loadError: refusal ? null : channels.error,
    reload: () => void channels.refetch(),
  };
}
