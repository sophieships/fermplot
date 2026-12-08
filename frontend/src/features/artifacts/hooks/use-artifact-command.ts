'use client';

import { commandSignature } from '@/hooks/use-command-replay';
import { type CommandRefusal, useReceiptCommand } from '@/hooks/use-receipt-command';
import type { ArtifactReceipt } from '@/lib/api/endpoints/artifacts';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import type { JobCommandReceipt } from '@/lib/api/endpoints/experiment-responses';
import { isAPIError } from '@/lib/api/errors';
import { useCurrentUser } from '@/providers/auth-provider';
import { refusalMessage } from '../lib/artifact-refusals';

function refusal(failure: unknown): CommandRefusal | null {
  const error =
    isAPIError(failure) && failure.status === 412
      ? 'The record changed since it was loaded. Nothing was saved. Review the current state before running the command again.'
      : refusalMessage(failure, 'The command was refused and nothing was saved.');
  return error === null ? null : { error };
}

/** Runs an artifact command with its revision precondition. */
export function useArtifactCommand(artifactId: string | null) {
  const { scopeKey } = useCurrentUser();
  const { run, ...command } = useReceiptCommand<ArtifactReceipt | JobCommandReceipt>({
    invalidate: [
      ['artifacts', scopeKey],
      ...(artifactId ? [['artifact', scopeKey, artifactId]] : []),
    ],
    refusal,
  });

  return {
    ...command,
    create: (
      spec: Parameters<typeof artifactsAPI.create>[0],
      preparation: Parameters<typeof artifactsAPI.create>[1]
    ) =>
      run(commandSignature('create', [spec, preparation]), (key) =>
        artifactsAPI.create(spec, preparation, key)
      ),
    addVersion: (
      id: string,
      spec: Parameters<typeof artifactsAPI.addVersion>[1],
      preparation: Parameters<typeof artifactsAPI.addVersion>[2],
      etag: string
    ) =>
      run(commandSignature('addVersion', [id, etag, spec, preparation]), (key) =>
        artifactsAPI.addVersion(id, spec, preparation, key, etag)
      ),
    refresh: (id: string, preparation: Parameters<typeof artifactsAPI.refresh>[1], etag: string) =>
      run(commandSignature('refresh', [id, etag, preparation]), (key) =>
        artifactsAPI.refresh(id, preparation, key, etag)
      ),
    archive: (id: string, etag: string) =>
      run(commandSignature('archive', [id, etag]), (key) => artifactsAPI.archive(id, key, etag)),
    cancelRequest: (id: string, etag: string) =>
      run(commandSignature('cancelRequest', [id, etag]), (key) =>
        artifactsAPI.cancelRequest(id, key, etag)
      ),
  };
}
