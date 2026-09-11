'use client';

import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useState } from 'react';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { isAPIError } from '@/lib/api/errors';
import { commandSignature, useCommandReplay } from '@/hooks/use-command-replay';
import type { ArtifactReceipt } from '@/lib/validation/artifacts.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { refusalMessage } from '../lib/artifact-refusals';

type ArtifactCommandState = {
  busy: boolean;
  error: string | null;
  receipt: ArtifactReceipt | null;
};

/**
 * Runs a artifact command with its revision precondition. A lost-response retry reuses
 * the key only for the same route, target, revision and body; a refusal clears that key.
 */
export function useArtifactCommand(artifactId: string | null) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const replay = useCommandReplay();
  const [state, setState] = useState<ArtifactCommandState>({
    busy: false,
    error: null,
    receipt: null,
  });
  const invalidate = useCallback(async () => {
    await client.invalidateQueries({ queryKey: ['artifacts', scopeKey] });
    if (artifactId) {
      await client.invalidateQueries({ queryKey: ['artifact', scopeKey, artifactId] });
    }
  }, [artifactId, client, scopeKey]);

  const run = useCallback(
    async (
      signature: string,
      send: (key: string) => Promise<ArtifactReceipt>
    ): Promise<ArtifactReceipt | null> => {
      const attempt = replay.begin(signature);
      if (!attempt) return null;
      setState({ busy: true, error: null, receipt: null });
      try {
        const receipt = await send(attempt.key);
        replay.confirm(attempt);
        if (replay.isMounted()) setState({ busy: false, error: null, receipt });
        await invalidate();
        return receipt;
      } catch (failure) {
        if (!replay.isMounted()) return null;
        const refused =
          isAPIError(failure) && failure.status === 412
            ? 'This artifact changed since it was loaded. Nothing was saved. Review the current state before running the command again.'
            : refusalMessage(failure, 'The command was refused and nothing was saved.');
        if (refused !== null) {
          replay.confirm(attempt);
          setState({ busy: false, receipt: null, error: refused });
          await invalidate();
          return null;
        }
        replay.retain(attempt);
        setState({
          busy: false,
          receipt: null,
          error:
            'The result could not be confirmed. Retry to recover the same command; it will not be applied twice.',
        });
        return null;
      } finally {
        replay.finish();
      }
    },
    [invalidate, replay]
  );

  return {
    ...state,
    reset: () => {
      replay.reset();
      setState({ busy: false, error: null, receipt: null });
    },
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
    refresh: (
      id: string,
      preparation: Parameters<typeof artifactsAPI.refresh>[1],
      etag: string
    ) =>
      run(commandSignature('refresh', [id, etag, preparation]), (key) =>
        artifactsAPI.refresh(id, preparation, key, etag)
      ),
    archive: (id: string, etag: string) =>
      run(commandSignature('archive', [id, etag]), (key) => artifactsAPI.archive(id, key, etag)),
    cancelRequest: (id: string) =>
      run(commandSignature('cancelRequest', id), (key) => artifactsAPI.cancelRequest(id, key)),
  };
}
