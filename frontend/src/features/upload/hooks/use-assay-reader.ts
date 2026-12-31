import { skipToken, useQuery } from '@tanstack/react-query';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { type AssayReaderName, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { isAPIError } from '@/lib/api/errors';
import type { paths } from '@/lib/api/generated/openapi';
import { importText } from '@/lib/import-message';
import { useCurrentUser } from '@/providers/auth-provider';
import { useStagedFile } from './use-staged-file';

type KeyRefusal =
  paths['/api/source-files/{source_file_id}/assay-reader-keys']['get']['responses'][422]['content']['application/json']['detail'];

const RUN_CHOICES = 200;

export function useUploadRuns() {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['upload-runs', scopeKey],
    queryFn: ({ signal }) => runsAPI.list({ limit: RUN_CHOICES }, { signal }),
    retry: false,
  });
}

function keyRefusal(failure: unknown): string | null {
  if (!isAPIError(failure) || failure.status !== 422) return null;
  const detail = (failure.body as { detail?: KeyRefusal } | null)?.detail;
  if (!detail || !('message' in detail)) return null;
  return importText(
    detail.code,
    'row' in detail ? `${detail.message} (line ${detail.row}).` : undefined
  );
}

/** Stages an analyser file once and reads the keys an upload with `reader` must map. */
export function useAssayReader(file: File, reader: AssayReaderName) {
  const { scopeKey } = useCurrentUser();
  const stage = useStagedFile(file);
  const { stagedId } = stage;

  const keys = useQuery({
    queryKey: ['source-file-assay-reader-keys', scopeKey, stagedId, reader],
    queryFn:
      stagedId === null
        ? skipToken
        : ({ signal }) => sourceFilesAPI.assayReaderKeys(stagedId, reader, { signal }),
    staleTime: Number.POSITIVE_INFINITY,
    retry: false,
  });

  const runs = useUploadRuns();

  const refusal = keyRefusal(keys.error);
  return {
    stagedId,
    keys: keys.data?.keys ?? null,
    runs: runs.data?.runs ?? [],
    reading: stage.busy || keys.isFetching,
    error: stage.error ?? refusal,
    loadError: (refusal ? null : keys.error) ?? runs.error,
    reload: () => {
      if (keys.isError && !refusal) void keys.refetch();
      if (runs.isError) void runs.refetch();
    },
  };
}
