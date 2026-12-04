'use client';

import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';
import { LoadError } from '@/components/load-error';
import { OptionSelect } from '@/components/option-select';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription } from '@/components/ui/alert';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import { permitsWorkspaceWrite } from '@/features/runs/lib/workspace-role';
import { isAPIError } from '@/lib/api/errors';
import { cn } from '@/lib/utils';
import {
  BOARD_ITEM_LIMIT,
  BoardDocumentSchema,
  BoardModeSchema,
} from '@/lib/validation/boards.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { BoardAddItem } from './components/board-add-item';
import { BoardItemCard, type MoveDirection } from './components/board-item-card';
import { BoardTextCell } from './components/board-text-cell';
import { PublicationDialog } from './components/publication-dialog';
import { useBoardCommand } from './hooks/use-board-command';
import { useBoard, useItemMaterializations, useTemplateTitle } from './hooks/use-boards';
import { authorshipLabel, authorshipNote, MODE_LABELS } from './lib/board-display';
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

export default function BoardEditorView({ boardId }: { boardId: string }) {
  const notesId = useId();
  const { principal } = useCurrentUser();
  const query = useBoard(boardId);
  const boardState = query.data?.data.board.state;
  const knownMode = BoardModeSchema.safeParse(query.data?.data.board.mode).success;
  const canEdit =
    knownMode &&
    (boardState === 'active' || boardState === 'archived') &&
    permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician');
  const command = useBoardCommand(boardId);
  const templateTitle = useTemplateTitle(Boolean(query.data?.data.board.template));
  const [draft, setDraft] = useState<BoardDraft | null>(null);
  const [loadedRevision, setLoadedRevision] = useState<number | null>(null);
  const [invalid, setInvalid] = useState<string[]>([]);
  const [writing, setWriting] = useState(false);
  const [textSaving, setTextSaving] = useState(false);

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
  // A reader who cannot edit holds no draft, so they always follow the saved board.
  if (
    saved &&
    revision !== null &&
    (loadedRevision === null || (!canEdit && (draft !== saved || loadedRevision !== revision)))
  ) {
    setDraft(saved);
    setLoadedRevision(revision);
  }

  const items = useMemo(() => draft?.items ?? [], [draft]);
  const materializations = useItemMaterializations(
    items.map((item) => item.shownMaterializationId)
  );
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
  // revision that moved, because the draft still holds the arrangement it replaced. The
  // revision the user's own last command produced is not a move: the refetch it triggers
  // lands before the command resolves.
  const ownRevision = command.receipt ? Number(command.receipt.result.record_revision) : null;
  const moveOutOfDate =
    canEdit &&
    loadedRevision !== null &&
    revision !== null &&
    revision !== loadedRevision &&
    revision !== ownRevision;

  const save = async () => {
    if (!canEdit || boardState !== 'active' || !draft || !etag || moveOutOfDate) return;
    const document = toDocument(draft);
    const parsed = BoardDocumentSchema.safeParse(document);
    if (!parsed.success) {
      setInvalid(parsed.error.issues.map((issue) => `${issue.path.join('.')}: ${issue.message}`));
      return;
    }
    setInvalid([]);
    const receipt = await command.update(boardId, parsed.data, etag);
    if (receipt) {
      toast.success('Board saved');
      const reloaded = await query.refetch();
      const next = reloaded.data?.data;
      if (next) {
        setDraft(draftFromDetail(next));
        setLoadedRevision(next.board.record_revision);
      }
    }
  };

  const archive = async () => {
    if (canEdit && boardState === 'active' && etag && (await command.archive(boardId, etag))) {
      toast.success('Board archived');
    }
  };

  if (query.isPending || !draft || !detail) {
    if (query.error) {
      return (
        <PageContainer>
          {isAPIError(query.error) && query.error.status === 404 ? (
            <Alert variant="error">
              <AlertDescription>This board is not visible in this workspace.</AlertDescription>
            </Alert>
          ) : (
            <LoadError error={query.error} onRetry={() => void query.refetch()} />
          )}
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
  const template = board.template ? templateTitle(board.template.key) : null;
  const archived = board.state === 'archived';
  const dirty = saved !== null && draftChanged(saved, draft);
  const composing = writing && canEdit && !archived;
  const pending = dirty || composing;
  const full = items.length >= BOARD_ITEM_LIMIT;
  const layoutMode = draft.mode === 'grid' ? 'grid' : 'document';
  const publishable = draft.mode === 'document';
  const notes = [
    ...(publishable ? [] : ['Only document boards can be published.']),
    ...(dirty
      ? [
          publishable
            ? 'Save or cancel the changes before publishing or archiving.'
            : 'Save or cancel the changes before archiving.',
        ]
      : []),
    ...(composing
      ? [
          publishable
            ? 'Add or discard the text before publishing or archiving.'
            : 'Add or discard the text before archiving.',
        ]
      : []),
  ];
  const agentAuthored =
    board.authorship === 'agent' || board.creator.credential_kind === 'delegated';

  return (
    <PageContainer>
      <div className="space-y-5">
        {authorshipNote(board.creator) && (
          <p data-testid="agent-draft" className="text-muted-foreground text-sm">
            {authorshipNote(board.creator)}
          </p>
        )}
        <PageHeader
          className="bg-background sticky top-0 z-10 py-2"
          title={board.title}
          actions={
            canEdit ? (
              <div className="flex flex-col items-end gap-1">
                <div className="flex flex-wrap items-center justify-end gap-2">
                  {dirty ? (
                    <>
                      <span className="text-muted-foreground text-xs">Unsaved changes</span>
                      <Button
                        disabled={moveOutOfDate || command.busy || textSaving}
                        onClick={() => void save()}
                      >
                        {command.busy ? 'Saving…' : 'Save board'}
                      </Button>
                      <Button variant="ghost" disabled={command.busy || textSaving} onClick={adopt}>
                        Cancel
                      </Button>
                    </>
                  ) : null}
                  <PublicationDialog
                    boardId={boardId}
                    title={board.title}
                    disabled={
                      !publishable ||
                      archived ||
                      pending ||
                      moveOutOfDate ||
                      command.busy ||
                      etag === null
                    }
                    describedBy={notes.length ? notesId : undefined}
                  />
                  <BoardAddItem
                    items={items}
                    disabled={archived || full || textSaving}
                    onPlace={(placed) =>
                      setItems([...items, placedItem({ ...placed, itemKey: nextItemKey(items) })])
                    }
                  />
                  <Button
                    variant="outline"
                    disabled={archived || full || writing}
                    onClick={() => setWriting(true)}
                  >
                    Add text
                  </Button>
                  <AlertDialog>
                    <AlertDialogTrigger asChild>
                      <Button
                        variant="outline"
                        disabled={archived || pending || etag === null || command.busy}
                        aria-describedby={pending ? notesId : undefined}
                      >
                        Archive
                      </Button>
                    </AlertDialogTrigger>
                    <AlertDialogContent>
                      <AlertDialogHeader>
                        <AlertDialogTitle>Archive this board?</AlertDialogTitle>
                        <AlertDialogDescription>
                          An archived board cannot be edited or restored.
                        </AlertDialogDescription>
                      </AlertDialogHeader>
                      <AlertDialogFooter>
                        <AlertDialogCancel>Cancel</AlertDialogCancel>
                        <AlertDialogAction onClick={() => void archive()}>
                          Archive board
                        </AlertDialogAction>
                      </AlertDialogFooter>
                    </AlertDialogContent>
                  </AlertDialog>
                </div>
                {notes.length ? (
                  <p id={notesId} className="text-muted-foreground text-right text-xs">
                    {notes.join(' ')}
                  </p>
                ) : null}
              </div>
            ) : undefined
          }
        >
          <div className="mt-2 flex flex-wrap gap-1">
            {archived ? (
              <Badge variant="outline">Archived</Badge>
            ) : board.state !== 'active' ? (
              <Badge variant="outline">Unknown status</Badge>
            ) : null}
            {!knownMode ? <Badge variant="outline">Unknown mode</Badge> : null}
            {agentAuthored ? (
              <Badge variant="outline" title={authorshipNote(board.creator)}>
                {authorshipLabel(board.authorship, board.creator)}
              </Badge>
            ) : null}
            {template ? <Badge variant="outline">From {template}</Badge> : null}
          </div>
        </PageHeader>

        {archived ? (
          <Alert variant="warning">
            <AlertDescription>This board is archived and takes no further edits.</AlertDescription>
          </Alert>
        ) : null}

        {moveOutOfDate ? (
          <Alert variant="warning">
            <AlertDescription className="flex flex-wrap items-center gap-3">
              <span className="flex-1">Someone else changed this board. Nothing was saved.</span>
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

        {canEdit ? (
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
              <OptionSelect
                className="w-36"
                value={draft.mode}
                disabled={archived}
                onChange={(mode) => setDraft({ ...draft, mode })}
                options={(['grid', 'document'] as const).map((mode) => ({
                  value: mode,
                  label: MODE_LABELS[mode],
                }))}
              />
            </label>
          </div>
        ) : null}

        {items.length === 0 && !composing ? (
          <p className="text-muted-foreground text-sm">
            {canEdit
              ? 'This board holds nothing yet. Add an artifact or text.'
              : 'This board holds nothing yet.'}
          </p>
        ) : (
          <div
            className={cn(
              layoutMode === 'grid'
                ? 'grid gap-4 lg:grid-cols-12'
                : 'mx-auto flex w-full max-w-3xl flex-col gap-10'
            )}
          >
            {items.map((item, index) => (
              <BoardItemCard
                key={item.itemKey}
                item={item}
                items={items}
                index={index}
                mode={layoutMode}
                disabled={archived}
                editable={canEdit}
                result={{
                  data: materializations[index]?.data,
                  isPending: materializations[index]?.isPending ?? true,
                  error: materializations[index]?.error,
                  refetch: () => void materializations[index]?.refetch(),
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
            {composing ? (
              <div className={layoutMode === 'grid' ? 'lg:col-span-12' : undefined}>
                <BoardTextCell
                  items={items}
                  held={command.busy}
                  onDiscard={() => setWriting(false)}
                  onSaving={setTextSaving}
                  onComposed={(narrative) => {
                    setWriting(false);
                    setDraft((current) =>
                      current
                        ? {
                            ...current,
                            items: [
                              ...current.items,
                              placedItem({
                                ...narrative,
                                kind: 'markdown:v1',
                                itemKey: nextItemKey(current.items),
                              }),
                            ],
                          }
                        : current
                    );
                  }}
                />
              </div>
            ) : null}
          </div>
        )}
      </div>
    </PageContainer>
  );
}
