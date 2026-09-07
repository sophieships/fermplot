'use client';

import { useRouter } from 'next/navigation';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { PublicationDialog } from '@/features/reports/components/publication-dialog';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import { designSelectClass } from '@/features/experiments/lib/design-utils';
import { isAPIError } from '@/lib/api/errors';
import {
  BOARD_ITEM_LIMIT,
  BoardDocumentSchema,
  type BoardMode,
} from '@/lib/validation/boards.schema';
import { cn } from '@/lib/utils';
import { BoardAddItem } from './components/board-add-item';
import { BoardItemCard, type MoveDirection } from './components/board-item-card';
import { BoardNarrativeComposer } from './components/board-narrative-composer';
import {
  authorshipLabel,
  authorshipNote,
  MODE_DESCRIPTIONS,
  MODE_LABELS,
} from './lib/board-display';
import {
  type BoardDraft,
  type DraftItem,
  draftChanged,
  draftFromDetail,
  moved,
  nextItemKey,
  placedItem,
  toDocument,
  withoutItem,
} from './lib/board-document';
import { useBoard, useItemMaterializations } from './hooks/use-boards';
import { useBoardCommand } from './hooks/use-board-command';

export default function BoardEditorView({ boardId }: { boardId: string }) {
  const router = useRouter();
  const query = useBoard(boardId);
  const command = useBoardCommand(boardId);
  const [draft, setDraft] = useState<BoardDraft | null>(null);
  const [loadedRevision, setLoadedRevision] = useState<number | null>(null);
  const [invalid, setInvalid] = useState<string[]>([]);

  const detail = query.data?.data ?? null;
  const etag = query.data?.etag ?? null;
  const revision = detail?.board.record_revision ?? null;
  const saved = useMemo(() => (detail ? draftFromDetail(detail) : null), [detail]);

  const adopt = useCallback(() => {
    if (!saved || revision === null) return;
    setDraft(saved);
    setLoadedRevision(revision);
    setInvalid([]);
    command.reset();
  }, [command, revision, saved]);

  // An unsaved edit is never replaced by a refetch; a moved board is reviewed explicitly.
  useEffect(() => {
    if (saved && revision !== null && loadedRevision === null) {
      setDraft(saved);
      setLoadedRevision(revision);
    }
  }, [loadedRevision, revision, saved]);

  const items = useMemo(() => draft?.items ?? [], [draft]);
  const materializations = useItemMaterializations(items.map((item) => item.shownMaterializationId));
  const controls = useRef(new Map<string, HTMLButtonElement | null>());
  const justMoved = useRef<{ key: string; direction: MoveDirection } | null>(null);

  // A moved item carries its controls with it, but the one that was pressed can become
  // disabled at either end, and a disabled button drops the keyboard back to the document.
  useEffect(() => {
    const target = justMoved.current;
    if (target === null) return;
    justMoved.current = null;
    const pressed = controls.current.get(`${target.key}:${target.direction}`);
    const sibling = controls.current.get(
      `${target.key}:${target.direction === 'up' ? 'down' : 'up'}`
    );
    (pressed && !pressed.disabled ? pressed : sibling)?.focus();
  }, [items]);

  const setItems = (next: DraftItem[]) => {
    if (!draft) return;
    setDraft({ ...draft, items: next });
  };
  const patchItem = (itemKey: string, patch: Partial<DraftItem>) =>
    setItems(items.map((item) => (item.itemKey === itemKey ? { ...item, ...patch } : item)));

  // The read this draft was made from; a save against a newer one would overwrite the
  // revision that moved, because the draft still holds the arrangement it replaced.
  const moveOutOfDate = loadedRevision !== null && revision !== null && revision !== loadedRevision;

  const save = async () => {
    if (!draft || !etag || moveOutOfDate) return;
    const document = toDocument(draft);
    const parsed = BoardDocumentSchema.safeParse(document);
    if (!parsed.success) {
      setInvalid(parsed.error.issues.map((issue) => `${issue.path.join('.')}: ${issue.message}`));
      return;
    }
    setInvalid([]);
    const receipt = await command.update(boardId, parsed.data, etag);
    if (receipt) {
      const reloaded = await query.refetch();
      const next = reloaded.data?.data;
      if (next) {
        setDraft(draftFromDetail(next));
        setLoadedRevision(next.board.record_revision);
      }
    }
  };

  if (query.isPending || !draft || !detail) {
    if (query.error) {
      const missing = isAPIError(query.error) && query.error.status === 404;
      return (
        <PageContainer>
          <Alert variant="error">
            <AlertDescription>
              {missing
                ? 'This board is not visible in this workspace.'
                : 'This board could not be loaded.'}
            </AlertDescription>
          </Alert>
        </PageContainer>
      );
    }
    return (
      <PageContainer>
        <Skeleton className="h-64 w-full" />
      </PageContainer>
    );
  }

  const board = detail.board;
  const archived = board.state === 'archived';
  const dirty = saved !== null && draftChanged(saved, draft);
  const full = items.length >= BOARD_ITEM_LIMIT;

  return (
    <PageContainer>
      <div className="space-y-5">
        {authorshipNote(board.creator) && (
          <p data-testid="agent-draft" className="text-muted-foreground text-sm">
            {authorshipNote(board.creator)}
          </p>
        )}
        <PageHeader
          title={board.title}
          description={`${MODE_LABELS[board.mode]} · revision ${board.record_revision} · ${board.item_count} item${board.item_count === 1 ? '' : 's'}`}
          actions={
            <div className="flex flex-wrap gap-2">
              {draft.mode === 'document' ? (
                <PublicationDialog
                  boardId={boardId}
                  disabled={archived || dirty || moveOutOfDate || command.busy || etag === null}
                />
              ) : null}
              <BoardAddItem
                items={items}
                disabled={archived || full}
                onPlace={(placed) =>
                  setItems([
                    ...items,
                    placedItem({ ...placed, itemKey: nextItemKey(items) }),
                  ])
                }
              />
              <BoardNarrativeComposer
                items={items}
                disabled={archived || full}
                onComposed={(narrative) =>
                  setItems([
                    ...items,
                    placedItem({
                      ...narrative,
                      kind: 'markdown:v1',
                      itemKey: nextItemKey(items),
                    }),
                  ])
                }
              />
              <Button
                variant="outline"
                disabled={archived || dirty || etag === null || command.busy}
                onClick={() => etag && void command.archive(boardId, etag)}
              >
                Archive
              </Button>
            </div>
          }
        >
          <div className="mt-2 flex flex-wrap gap-1">
            {archived ? <Badge variant="outline">Archived</Badge> : null}
            <Badge variant="outline" title={authorshipNote(board.creator)}>
              {authorshipLabel(board.authorship, board.creator)}
            </Badge>
            {board.template ? (
              <Badge variant="outline">
                From {board.template.key} v{board.template.version}
              </Badge>
            ) : null}
          </div>
        </PageHeader>

        {archived ? (
          <Alert variant="warning">
            <AlertDescription>
              This board is archived. Every item, artifact and citation pin is preserved, and it
              takes no further edits.
            </AlertDescription>
          </Alert>
        ) : null}

        {moveOutOfDate ? (
          <Alert variant="warning">
            <AlertDescription className="flex flex-wrap items-center gap-3">
              <span className="flex-1">
                This board is now at revision {revision}; these edits were made against{' '}
                {loadedRevision}. Nothing was saved.
              </span>
              <Button variant="outline" size="sm" onClick={adopt}>
                Load the current board
              </Button>
            </AlertDescription>
          </Alert>
        ) : null}

        {full ? (
          <Alert variant="warning">
            <AlertDescription>
              This board holds the {BOARD_ITEM_LIMIT} items a board may hold. Remove one before
              adding another.
            </AlertDescription>
          </Alert>
        ) : null}

        {command.error ? (
          <Alert variant="error">
            <AlertDescription className="flex flex-wrap items-center gap-3">
              <span className="flex-1">{command.error}</span>
              {command.conflict ? (
                <Button variant="outline" size="sm" onClick={adopt}>
                  Review the current board
                </Button>
              ) : null}
            </AlertDescription>
          </Alert>
        ) : null}

        {command.receipt ? (
          <Alert variant="success">
            <AlertDescription>
              Committed as receipt {command.receipt.receipt_id} ({command.receipt.operation}).
            </AlertDescription>
          </Alert>
        ) : null}

        {invalid.length > 0 ? (
          <Alert variant="error">
            <AlertDescription>
              <p className="font-medium">This arrangement cannot be submitted:</p>
              <ul className="mt-1 list-disc pl-5">
                {invalid.map((issue) => (
                  <li key={issue}>{issue}</li>
                ))}
              </ul>
            </AlertDescription>
          </Alert>
        ) : null}

        <div className="flex flex-wrap items-end gap-3">
          <label className="text-sm">
            <span className="text-muted-foreground mb-1 block text-xs">Title</span>
            <Input
              value={draft.title}
              disabled={archived}
              onChange={(event) => setDraft({ ...draft, title: event.target.value })}
            />
          </label>
          <label className="text-sm">
            <span className="text-muted-foreground mb-1 block text-xs">Arrangement</span>
            <select
              className={designSelectClass}
              value={draft.mode}
              disabled={archived}
              onChange={(event) => setDraft({ ...draft, mode: event.target.value as BoardMode })}
            >
              {(['grid', 'document'] as const).map((mode) => (
                <option key={mode} value={mode}>
                  {MODE_LABELS[mode]}
                </option>
              ))}
            </select>
            <span className="text-muted-foreground mt-1 block text-xs">
              {MODE_DESCRIPTIONS[draft.mode]}
            </span>
          </label>
        </div>

        {items.length === 0 ? (
          <p className="text-muted-foreground text-sm">
            This board holds nothing yet. Add a saved artifact, or start from a template.
          </p>
        ) : (
          <div
            className={cn(
              'gap-4',
              draft.mode === 'grid' ? 'grid lg:grid-cols-12' : 'flex flex-col'
            )}
          >
            {items.map((item, index) => (
              <BoardItemCard
                key={item.itemKey}
                item={item}
                items={items}
                index={index}
                mode={draft.mode}
                disabled={archived}
                result={{
                  data: materializations[index]?.data,
                  isPending: materializations[index]?.isPending ?? true,
                  error: materializations[index]?.error,
                }}
                registerControl={(direction, node) =>
                  controls.current.set(`${item.itemKey}:${direction}`, node)
                }
                callbacks={{
                  onMove: (direction) => {
                    justMoved.current = { key: item.itemKey, direction };
                    setItems(moved(items, index, direction === 'up' ? -1 : 1));
                  },
                  onRemove: () => setItems(withoutItem(items, item.itemKey)),
                  onCaption: (caption) => patchItem(item.itemKey, { caption }),
                  onBinding: (binding) =>
                    patchItem(item.itemKey, {
                      binding,
                      pinnedMaterializationId:
                        binding === 'pinned' ? item.shownMaterializationId : null,
                    }),
                  onDetach: () => patchItem(item.itemKey, { detached: true }),
                  onRebind: (citations) => patchItem(item.itemKey, { citations }),
                }}
              />
            ))}
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2">
          <Button
            disabled={archived || !dirty || moveOutOfDate || command.busy}
            onClick={() => void save()}
          >
            {command.busy ? 'Saving…' : 'Save board'}
          </Button>
          <Button variant="ghost" disabled={!dirty || command.busy} onClick={adopt}>
            Cancel
          </Button>
          {dirty ? (
            <span className="text-muted-foreground text-xs">
              Unsaved changes. Removing an item here never deletes its artifact or its history;
              archiving waits until they are saved or cancelled.
            </span>
          ) : null}
        </div>

        <Button variant="ghost" size="sm" onClick={() => router.push('/boards')}>
          Back to boards
        </Button>
      </div>
    </PageContainer>
  );
}
