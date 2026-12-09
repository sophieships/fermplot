'use client';

import { Link } from '@tanstack/react-router';
import { useRef, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { OptionSelect } from '@/components/option-select';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { boardsAPI } from '@/lib/api/endpoints/boards';
import { BOARD_ITEM_LIMIT, type BoardDocument } from '@/lib/validation/boards.schema';
import { DEFAULT_PUBLICATION_LAYOUT } from '@/lib/validation/publication-layout.schema';
import { useBoardCommand } from '../hooks/use-board-command';
import { useBoardPages } from '../hooks/use-boards';
import { refusalMessage } from '../lib/board-display';
import { draftFromDetail, nextItemKey, toDocument } from '../lib/board-document';

type Placement = { boardId: string; document: BoardDocument; etag: string };

async function placementOn(boardId: string, artifactId: string): Promise<Placement | null> {
  const board = await boardsAPI.get(boardId);
  const draft = draftFromDetail(board.data);
  const current = toDocument(draft);
  if (current.items.length >= BOARD_ITEM_LIMIT) return null;
  return {
    boardId,
    etag: board.etag,
    document: {
      ...current,
      items: [
        ...current.items,
        {
          item_key: nextItemKey(draft.items),
          artifact_id: artifactId,
          binding: 'current',
          pinned_materialization_id: null,
          caption: null,
          layout: DEFAULT_PUBLICATION_LAYOUT,
          detached: false,
          citations: [],
        },
      ],
    },
  };
}

/**
 * Place an artifact that was just saved onto an existing board. The board is re-read so
 * the submitted document is the whole current arrangement plus this one item, and the
 * `If-Match` revision is the one that read reported. After an uncertain result the kept
 * placement is sent again unchanged, since a re-read would see the committed item.
 */
export function AddToBoard({ artifactId }: { artifactId: string }) {
  const boards = useBoardPages('active');
  const [boardId, setBoardId] = useState('');
  const [failure, setFailure] = useState<string | null>(null);
  const [added, setAdded] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const kept = useRef<Placement | null>(null);
  const command = useBoardCommand(boardId === '' ? null : boardId);
  const options = boards.data?.pages.flatMap((page) => page.items) ?? [];

  const add = async () => {
    if (boardId === '') return;
    setFailure(null);
    setBusy(true);
    try {
      const replay = command.uncertain && kept.current?.boardId === boardId ? kept.current : null;
      const placement = replay ?? (await placementOn(boardId, artifactId));
      if (placement === null) {
        setFailure(
          `That board already holds the ${BOARD_ITEM_LIMIT} items a board may hold. Remove one there before placing this artifact.`
        );
        return;
      }
      kept.current = placement;
      const receipt = await command.update(placement.boardId, placement.document, placement.etag);
      if (receipt) setAdded(placement.boardId);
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
        <Link className="underline" to="/boards/$id" params={{ id: added }}>
          Open it
        </Link>
        .
      </p>
    );
  }

  return (
    <div className="space-y-2">
      {boards.error ? (
        <LoadError error={boards.error} onRetry={() => void boards.refetch()} />
      ) : null}
      {options.length > 0 ? (
        <div className="flex flex-wrap items-end gap-2">
          <label className="w-56 max-w-full text-sm">
            <span className="text-muted-foreground mb-1 block text-xs">Add to board</span>
            <OptionSelect
              value={boardId}
              onChange={setBoardId}
              placeholder="Choose a board"
              options={options.map((board) => ({ value: board.id, label: board.title }))}
            />
          </label>
          <Button
            variant="outline"
            disabled={boardId === '' || busy || command.busy}
            onClick={() => void add()}
          >
            {busy || command.busy ? 'Adding…' : 'Add to board'}
          </Button>
        </div>
      ) : boards.error ? null : (
        <p className="text-muted-foreground text-sm">
          This workspace has no active board yet.{' '}
          <Link className="underline" to="/boards">
            Create one
          </Link>{' '}
          to place this evidence on it.
        </p>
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
