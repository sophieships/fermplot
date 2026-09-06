'use client';

import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { z } from 'zod';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { isAPIError } from '@/lib/api/errors';
import type { ArtifactReceipt } from '@/lib/validation/artifacts.schema';
import { useCurrentUser } from '@/providers/auth-provider';

const RefusalSchema = z.object({ detail: z.object({ code: z.string() }) });

export const COMMAND_REFUSALS: Record<string, string> = {
  inputs_changed:
    'The inputs changed while this command was being prepared. Nothing was saved. Read the current state and run it again.',
  command_busy: 'Another command on this artifact is still running. Try again in a moment.',
  idempotency_key_mismatch:
    'This idempotency key was already used for a different request. Start the command again.',
  artifact_archived: 'This artifact is archived. Its evidence stays readable, but it takes no commands.',
  artifact_kind_mismatch: 'A new version must keep the artifact’s own kind.',
  artifact_has_no_definition: 'This artifact has no definition to refresh yet.',
  precondition_required: 'This command needs the artifact’s current revision. Reload and retry.',
  not_found: 'This artifact is no longer visible in this workspace.',
};

/** A command that has been sent; `committed` marks the point after which a retry must not resend. */
type PendingCommand = { key: string; committed: boolean };

export type ArtifactCommandState = {
  busy: boolean;
  error: string | null;
  conflict: boolean;
  receipt: ArtifactReceipt | null;
};

/**
 * One artifact command with the shared receipt conventions: a fresh idempotency key per
 * attempt, `If-Match` on the artifact revision, and a retry after a lost response that
 * replays the same key instead of issuing a second change.
 */
export function useArtifactCommand(artifactId: string | null) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const pending = useRef<PendingCommand | null>(null);
  const [state, setState] = useState<ArtifactCommandState>({
    busy: false,
    error: null,
    conflict: false,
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

  const reset = useCallback(() => {
    pending.current = null;
    setState({ busy: false, error: null, conflict: false, receipt: null });
  }, []);

  const run = useCallback(
    async (send: (key: string) => Promise<ArtifactReceipt>): Promise<ArtifactReceipt | null> => {
      if (state.busy) return null;
      const command = pending.current ?? { key: `ui-${crypto.randomUUID()}`, committed: false };
      pending.current = command;
      setState({ busy: true, error: null, conflict: false, receipt: null });
      try {
        const receipt = await send(command.key);
        pending.current = null;
        if (mounted.current) setState({ busy: false, error: null, conflict: false, receipt });
        await invalidate();
        return receipt;
      } catch (failure) {
        if (!mounted.current) return null;
        const parsed = isAPIError(failure) ? RefusalSchema.safeParse(failure.body) : null;
        const code = parsed?.success ? parsed.data.detail.code : null;
        if (isAPIError(failure) && failure.status === 412) {
          pending.current = null;
          setState({
            busy: false,
            conflict: true,
            receipt: null,
            error:
              'This artifact changed since it was loaded. Nothing was saved. Review the current state before running the command again.',
          });
          await invalidate();
          return null;
        }
        if (isAPIError(failure) && failure.status < 500) {
          pending.current = null;
          setState({
            busy: false,
            conflict: false,
            receipt: null,
            error:
              (code && COMMAND_REFUSALS[code]) ??
              'The command was refused and nothing was saved.',
          });
          await invalidate();
          return null;
        }
        // The request may have committed; the same key must be replayed rather than reissued.
        pending.current = { ...command, committed: true };
        setState({
          busy: false,
          conflict: false,
          receipt: null,
          error:
            'The result could not be confirmed. Retry to recover the same command; it will not be applied twice.',
        });
        return null;
      }
    },
    [invalidate, state.busy]
  );

  return {
    ...state,
    reset,
    create: (
      spec: Parameters<typeof artifactsAPI.create>[0],
      preparation: Parameters<typeof artifactsAPI.create>[1]
    ) => run((key) => artifactsAPI.create(spec, preparation, key)),
    addVersion: (
      id: string,
      spec: Parameters<typeof artifactsAPI.addVersion>[1],
      preparation: Parameters<typeof artifactsAPI.addVersion>[2],
      etag: string
    ) => run((key) => artifactsAPI.addVersion(id, spec, preparation, key, etag)),
    refresh: (
      id: string,
      preparation: Parameters<typeof artifactsAPI.refresh>[1],
      etag: string
    ) => run((key) => artifactsAPI.refresh(id, preparation, key, etag)),
    archive: (id: string, etag: string) => run((key) => artifactsAPI.archive(id, key, etag)),
    cancelRequest: (id: string) => run((key) => artifactsAPI.cancelRequest(id, key)),
  };
}
