import { skipToken, useQuery } from '@tanstack/react-query';
import { sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { isAPIError } from '@/lib/api/errors';
import { useCurrentUser } from '@/providers/auth-provider';
import { ambrRefusalText } from '../lib/ambr-refusals';
import { useStagedFile } from './use-staged-file';

/** Stages a station ZIP once and reads the channels an upload of it can name. */
export function useStationChannels(file: File) {
  const { scopeKey } = useCurrentUser();
  const stage = useStagedFile(file);
  const { stagedId } = stage;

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
    stageError: stage.uncertain ? stage.error : null,
    retryStage: stage.retry,
    error: (stage.uncertain ? null : stage.error) ?? refusal,
    loadError: refusal ? null : channels.error,
    reload: () => void channels.refetch(),
  };
}
