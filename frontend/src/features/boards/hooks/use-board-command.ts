'use client';

import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { boardsAPI, templatesAPI } from '@/lib/api/endpoints/boards';
import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { newIdempotencyKey } from '@/lib/api/idempotency';
import type { BoardDocument, BoardReceipt } from '@/lib/validation/boards.schema';
import type { TemplateBindings } from '@/lib/validation/artifact-templates.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { refusalMessage } from '../lib/board-display';

type BoardCommandState = {
  busy: boolean;
  error: string | null;
  conflict: boolean;
  receipt: BoardReceipt | null;
};

const IDLE: BoardCommandState = { busy: false, error: null, conflict: false, receipt: null };

type Retained = { signature: string; key: string };

function signatureOf(operation: string, body: unknown): string {
  return JSON.stringify([operation, body]);
}

/**
 * Runs a board command with its revision precondition. A lost-response retry reuses
 * the key only for the same route, target, revision and body; a refusal clears that key.
 */
export function useBoardCommand(boardId: string | null) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const retained = useRef<Retained | null>(null);
  const running = useRef(false);
  const mounted = useRef(true);
  const [state, setState] = useState<BoardCommandState>(IDLE);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const invalidate = useCallback(async () => {
    await client.invalidateQueries({ queryKey: ['boards', scopeKey] });
    if (boardId) await client.invalidateQueries({ queryKey: ['board', scopeKey, boardId] });
  }, [boardId, client, scopeKey]);

  const run = useCallback(
    async (
      signature: string,
      send: (key: string) => Promise<BoardReceipt>
    ): Promise<BoardReceipt | null> => {
      if (running.current) return null;
      running.current = true;
      const replay = retained.current?.signature === signature ? retained.current : null;
      const key = replay?.key ?? newIdempotencyKey();
      setState({ ...IDLE, busy: true });
      try {
        const receipt = await send(key);
        if (replay) retained.current = null;
        if (mounted.current) setState({ ...IDLE, receipt });
        await invalidate();
        return receipt;
      } catch (failure) {
        if (!mounted.current) return null;
        if (isUnsentRequest(failure)) {
          setState({
            ...IDLE,
            error: 'This arrangement is not one the server accepts, so nothing was sent.',
          });
          return null;
        }
        if (isAPIError(failure) && failure.status === 412) {
          if (replay) retained.current = null;
          setState({
            ...IDLE,
            conflict: true,
            error:
              'This board changed since it was loaded. Nothing was saved. Review the current board before saving again.',
          });
          await invalidate();
          return null;
        }
        if (isAPIError(failure) && failure.status < 500) {
          if (replay) retained.current = null;
          setState({
            ...IDLE,
            error: refusalMessage(failure, 'The command was refused and nothing was saved.'),
          });
          await invalidate();
          return null;
        }
        retained.current = { signature, key };
        setState({
          ...IDLE,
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
      setState(IDLE);
    },
    create: (document: BoardDocument) =>
      run(signatureOf('create', document), (key) => boardsAPI.create(document, key)),
    update: (id: string, document: BoardDocument, etag: string) =>
      run(signatureOf('update', [id, etag, document]), (key) =>
        boardsAPI.update(id, document, key, etag)
      ),
    archive: (id: string, etag: string) =>
      run(signatureOf('archive', [id, etag]), (key) => boardsAPI.archive(id, key, etag)),
    instantiate: (templateKey: string, bindings: TemplateBindings) =>
      run(signatureOf('instantiate', [templateKey, bindings]), (key) =>
        templatesAPI.instantiate(templateKey, bindings, key)
      ),
  };
}
