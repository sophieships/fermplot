import { skipToken, useQuery } from '@tanstack/react-query';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { type AssayReaderName, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { isAPIError } from '@/lib/api/errors';
import type { paths } from '@/lib/api/generated/openapi';
import { importText } from '@/lib/import-message';
import { useCurrentUser } from '@/providers/auth-provider';
import type { ReviewFile } from '../lib/upload-destination';
import { useStagedFile } from './use-staged-file';

type KeyRefusal =
  paths['/api/source-files/{source_file_id}/assay-reader-keys']['get']['responses'][422]['content']['application/json']['detail'];

const RUN_CHOICES = 200;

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
export function useAssayReader(file: ReviewFile, reader: AssayReaderName, existingId?: string) {
  const { scopeKey } = useCurrentUser();
  const stage = useStagedFile('staged' in file ? null : file, !existingId);
  const stagedId = existingId ?? ('staged' in file ? file.staged.id : stage.stagedId);

  const keys = useQuery({
    queryKey: ['source-file-assay-reader-keys', scopeKey, stagedId, reader],
    queryFn:
      stagedId === null
        ? skipToken
        : ({ signal }) => sourceFilesAPI.assayReaderKeys(stagedId, reader, { signal }),
    staleTime: Number.POSITIVE_INFINITY,
    retry: false,
  });

  const runs = useQuery({
    queryKey: ['upload-assay-runs', scopeKey],
    enabled: !existingId,
    queryFn: ({ signal }) => runsAPI.list({ limit: RUN_CHOICES }, { signal }),
    retry: false,
  });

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
