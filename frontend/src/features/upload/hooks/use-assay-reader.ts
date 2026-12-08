'use client';

import { skipToken, useQuery } from '@tanstack/react-query';
import { useEffect, useRef } from 'react';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { runsAPI } from '@/lib/api/endpoints/runs';
import {
  type AssayReaderName,
  type StagedSourceFileReceipt,
  sourceFilesAPI,
} from '@/lib/api/endpoints/source-files';
import { isAPIError } from '@/lib/api/errors';
import type { paths } from '@/lib/api/generated/openapi';
import { useCurrentUser } from '@/providers/auth-provider';
import { fileIdentity } from '../lib/upload-destination';
import { plainUploadRefusal } from './use-plain-upload';

type KeyRefusal =
  paths['/api/source-files/{source_file_id}/assay-reader-keys']['get']['responses'][422]['content']['application/json']['detail'];

const RUN_CHOICES = 200;

function keyRefusal(failure: unknown): string | null {
  if (!isAPIError(failure) || failure.status !== 422) return null;
  const detail = (failure.body as { detail?: KeyRefusal } | null)?.detail;
  if (!detail || !('message' in detail)) return null;
  return 'row' in detail ? `${detail.message} (line ${detail.row}).` : `${detail.message}.`;
}

/** Stages an analyser file once and reads the keys an upload with `reader` must map. */
export function useAssayReader(file: File, reader: AssayReaderName) {
  const { scopeKey } = useCurrentUser();
  const stage = useReceiptCommand<StagedSourceFileReceipt>({
    invalidate: [],
    refusal: plainUploadRefusal,
    independentAttempts: true,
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
