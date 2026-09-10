'use client';

import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { isAPIError } from '@/lib/api/errors';
import { newIdempotencyKey } from '@/lib/api/idempotency';
import type { ArtifactReceipt } from '@/lib/validation/artifacts.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { refusalMessage } from '../lib/artifact-refusals';

type ArtifactCommandState = {
  busy: boolean;
  error: string | null;
  receipt: ArtifactReceipt | null;
};

type Retained = { signature: string; key: string };

function signatureOf(operation: string, body: unknown): string {
  return JSON.stringify([operation, body]);
}

/**
 * Runs a artifact command with its revision precondition. A lost-response retry reuses
 * the key only for the same route, target, revision and body; a refusal clears that key.
 */
export function useArtifactCommand(artifactId: string | null) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const retained = useRef<Retained | null>(null);
  // A ref, not `state.busy`: two clicks in one tick both read the pre-render state and the
  // second would issue a fresh idempotency key for the same command.
  const running = useRef(false);
  const [state, setState] = useState<ArtifactCommandState>({
    busy: false,
    error: null,
    receipt: null,
  });
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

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
      if (running.current) return null;
      running.current = true;
      const replay = retained.current?.signature === signature ? retained.current : null;
      const key = replay?.key ?? newIdempotencyKey();
      setState({ busy: true, error: null, receipt: null });
      try {
        const receipt = await send(key);
        if (replay) retained.current = null;
        if (mounted.current) setState({ busy: false, error: null, receipt });
        await invalidate();
        return receipt;
      } catch (failure) {
        if (!mounted.current) return null;
        const refused =
          isAPIError(failure) && failure.status === 412
            ? 'This artifact changed since it was loaded. Nothing was saved. Review the current state before running the command again.'
            : refusalMessage(failure, 'The command was refused and nothing was saved.');
        if (refused !== null) {
          if (replay) retained.current = null;
          setState({ busy: false, receipt: null, error: refused });
          await invalidate();
          return null;
        }
        retained.current = { signature, key };
        setState({
          busy: false,
          receipt: null,
          error:
            'The result could not be confirmed. Retry to recover the same command; it will not be applied twice.',
        });
        return null;
      } finally {
        running.current = false;
      }
    },
    [invalidate]
  );

  return {
    ...state,
    reset: () => {
      retained.current = null;
      setState({ busy: false, error: null, receipt: null });
    },
    create: (
      spec: Parameters<typeof artifactsAPI.create>[0],
      preparation: Parameters<typeof artifactsAPI.create>[1]
    ) =>
      run(signatureOf('create', [spec, preparation]), (key) =>
        artifactsAPI.create(spec, preparation, key)
      ),
    addVersion: (
      id: string,
      spec: Parameters<typeof artifactsAPI.addVersion>[1],
      preparation: Parameters<typeof artifactsAPI.addVersion>[2],
      etag: string
    ) =>
      run(signatureOf('addVersion', [id, etag, spec, preparation]), (key) =>
        artifactsAPI.addVersion(id, spec, preparation, key, etag)
      ),
    refresh: (
      id: string,
      preparation: Parameters<typeof artifactsAPI.refresh>[1],
      etag: string
    ) =>
      run(signatureOf('refresh', [id, etag, preparation]), (key) =>
        artifactsAPI.refresh(id, preparation, key, etag)
      ),
    archive: (id: string, etag: string) =>
      run(signatureOf('archive', [id, etag]), (key) => artifactsAPI.archive(id, key, etag)),
    cancelRequest: (id: string) =>
      run(signatureOf('cancelRequest', id), (key) => artifactsAPI.cancelRequest(id, key)),
  };
}
