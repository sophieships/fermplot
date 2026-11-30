'use client';

import { commandSignature } from '@/hooks/use-command-replay';
import { type CommandRefusal, useReceiptCommand } from '@/hooks/use-receipt-command';
import type { BoardReceipt } from '@/lib/api/endpoints/boards';
import { boardsAPI, templatesAPI } from '@/lib/api/endpoints/boards';
import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import type { TemplateBindings } from '@/lib/validation/artifact-templates.schema';
import type { BoardDocument } from '@/lib/validation/boards.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { refusalMessage } from '../lib/board-display';

function refusal(failure: unknown): CommandRefusal | null {
  if (isUnsentRequest(failure))
    return { error: 'This arrangement is not one the server accepts, so nothing was sent.' };
  if (!isAPIError(failure) || failure.status >= 500) return null;
  if (failure.status === 412)
    return {
      conflict: true,
      error:
        'This board changed since it was loaded. Nothing was saved. Review the current board before saving again.',
    };
  return { error: refusalMessage(failure, 'The command was refused and nothing was saved.') };
}

/** Runs a board command with its revision precondition. */
export function useBoardCommand(boardId: string | null) {
  const { scopeKey } = useCurrentUser();
  const { run, ...command } = useReceiptCommand<BoardReceipt>({
    invalidate: [['boards', scopeKey], ...(boardId ? [['board', scopeKey, boardId]] : [])],
    refusal,
  });

  return {
    ...command,
    create: (document: BoardDocument) =>
      run(commandSignature('create', document), (key) => boardsAPI.create(document, key)),
    update: (id: string, document: BoardDocument, etag: string) =>
      run(commandSignature('update', [id, etag, document]), (key) =>
        boardsAPI.update(id, document, key, etag)
      ),
    archive: (id: string, etag: string) =>
      run(commandSignature('archive', [id, etag]), (key) => boardsAPI.archive(id, key, etag)),
    instantiate: (templateKey: string, bindings: TemplateBindings) =>
      run(commandSignature('instantiate', [templateKey, bindings]), (key) =>
        templatesAPI.instantiate(templateKey, bindings, key)
      ),
  };
}
