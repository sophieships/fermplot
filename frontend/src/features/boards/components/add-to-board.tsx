'use client';

import Link from 'next/link';
import { useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { designSelectClass } from '@/features/experiments/lib/design-utils';
import { boardsAPI } from '@/lib/api/endpoints/boards';
import { BOARD_ITEM_LIMIT, type BoardDocument } from '@/lib/validation/boards.schema';
import { refusalMessage } from '../lib/board-display';
import { draftFromDetail, nextItemKey, toDocument } from '../lib/board-document';
import { useBoardPages } from '../hooks/use-boards';
import { useBoardCommand } from '../hooks/use-board-command';

/**
 * Place an artifact that was just saved onto an existing board. The board is re-read so
 * the submitted document is the whole current arrangement plus this one item, and the
 * `If-Match` revision is the one that read reported.
 */
export function AddToBoard({ artifactId }: { artifactId: string }) {
  const boards = useBoardPages('active');
  const [boardId, setBoardId] = useState('');
  const [failure, setFailure] = useState<string | null>(null);
  const [added, setAdded] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const command = useBoardCommand(boardId === '' ? null : boardId);
  const options = boards.data?.pages.flatMap((page) => page.items) ?? [];

  const add = async () => {
    if (boardId === '') return;
    setFailure(null);
    setBusy(true);
    try {
      const board = await boardsAPI.get(boardId);
      const draft = draftFromDetail(board.data);
      const current = toDocument(draft);
      if (current.items.length >= BOARD_ITEM_LIMIT) {
        setFailure(
          `That board already holds the ${BOARD_ITEM_LIMIT} items a board may hold. Remove one there before placing this artifact.`
        );
        return;
      }
      const document: BoardDocument = {
        ...current,
        items: [
          ...current.items,
          {
            item_key: nextItemKey(draft.items),
            artifact_id: artifactId,
            binding: 'current',
            pinned_materialization_id: null,
            caption: null,
            layout: { column_span: 12, row_span: 1 },
            detached: false,
            citations: [],
          },
        ],
      };
      const receipt = await command.update(boardId, document, board.etag);
      if (receipt) setAdded(boardId);
    } catch (error) {
      setFailure(refusalMessage(error, 'The board could not be read, so nothing was placed.'));
    } finally {
      setBusy(false);
    }
  };

  if (added) {
    return (
      <p className="text-sm">
        Added to the board.{' '}
        <Link className="underline" href={`/boards/${added}`}>
          Open it
        </Link>
        .
      </p>
    );
  }

  return (
    <div className="space-y-2">
      {options.length === 0 ? (
        <p className="text-muted-foreground text-sm">
          This workspace has no active board yet.{' '}
          <Link className="underline" href="/boards">
            Create one
          </Link>{' '}
          to place this evidence on it.
        </p>
      ) : (
        <div className="flex flex-wrap items-end gap-2">
          <label className="text-sm">
            <span className="text-muted-foreground mb-1 block text-xs">Add to board</span>
            <select
              className={designSelectClass}
              value={boardId}
              onChange={(event) => setBoardId(event.target.value)}
            >
              <option value="">Choose a board</option>
              {options.map((board) => (
                <option key={board.id} value={board.id}>
                  {board.title}
                </option>
              ))}
            </select>
          </label>
          <Button
            variant="outline"
            disabled={boardId === '' || busy || command.busy}
            onClick={() => void add()}
          >
            {busy || command.busy ? 'Adding…' : 'Add to board'}
          </Button>
        </div>
      )}

      {failure ? (
        <Alert variant="error">
          <AlertDescription>{failure}</AlertDescription>
        </Alert>
      ) : null}
      {command.error ? (
        <Alert variant="error">
          <AlertDescription>{command.error}</AlertDescription>
        </Alert>
      ) : null}
    </div>
  );
}
