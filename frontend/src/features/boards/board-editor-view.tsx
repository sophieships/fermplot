import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { LoadError } from '@/components/load-error';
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
import { useRevisionConfirmation } from '@/hooks/use-revision-confirmation';
import { isAPIError } from '@/lib/api/errors';
import { DOCUMENT_GRID, documentItemClasses } from '@/lib/render/document-layout';
import { toast } from '@/lib/toast';
import { cn } from '@/lib/utils';
import {
  BOARD_ITEM_LIMIT,
  type BoardDocument,
  BoardDocumentSchema,
} from '@/lib/validation/boards.schema';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';
import { BoardAddItem, type PlacedArtifact } from './components/board-add-item';
import { BoardItemCard, type MoveDirection } from './components/board-item-card';
import { BoardTextCell } from './components/board-text-cell';
import { PublicationDialog } from './components/publication-dialog';
import { useBoardCommand } from './hooks/use-board-command';
import { useBoard, useItemMaterializations, useTemplateTitle } from './hooks/use-boards';
import { authorshipLabel, authorshipNote } from './lib/board-display';
import {
  acknowledgeSave,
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

type BoardSave = { draft: BoardDraft; document: BoardDocument; etag: string };

export default function BoardEditorView({ boardId }: { boardId: string }) {
  const notesId = useId();
  const { principal } = useCurrentUser();
  const query = useBoard(boardId);
  const boardState = query.data?.data.board.state;
  const canEdit =
    (boardState === 'active' || boardState === 'archived') &&
    permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician');
  const command = useBoardCommand(boardId);
  const templateTitle = useTemplateTitle(Boolean(query.data?.data.board.template));
  const [draft, setDraft] = useState<BoardDraft | null>(null);
  const [loadedRevision, setLoadedRevision] = useState<number | null>(null);
  const [submitted, setSubmitted] = useState<BoardSave | null>(null);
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
    setSubmitted(null);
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

  const ownRevision =
    revision !== null && String(revision) === command.receipt?.result.record_revision;
  const needsRead =
    submitted &&
    command.receipt &&
    (query.isRefetchError || (!ownRevision && revision === loadedRevision));
  const busy = command.busy || Boolean(needsRead);
  const retry = command.uncertain ? submitted : null;
  const needsReview =
    canEdit && (command.conflict || (revision !== loadedRevision && !ownRevision));
  const reviewNeedsRead = revision === loadedRevision || query.isRefetchError;
  const saveBlocked =
    !canEdit || boardState !== 'active' || needsReview || busy || retry !== null || textSaving;

  if (submitted && !busy && !retry) {
    if (ownRevision && saved && draft) {
      setDraft(acknowledgeSave(draft, submitted.draft, saved));
      setLoadedRevision(revision);
    }
    setSubmitted(null);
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

  const append = (placed: PlacedArtifact) =>
    setDraft((current) => {
      if (!current) return current;
      const item = placedItem({ ...placed, itemKey: nextItemKey(current.items) });
      return { ...current, items: [...current.items, item] };
    });

  const submit = async (attempt: BoardSave) => {
    setSubmitted(attempt);
    if (await command.update(boardId, attempt.document, attempt.etag)) toast.success('Board saved');
  };

  const save = async () => {
    if (saveBlocked || !draft || !etag) return;
    const document = toDocument(draft);
    const parsed = BoardDocumentSchema.safeParse(document);
    if (!parsed.success) {
      setInvalid(parsed.error.issues.map((issue) => `${issue.path.join('.')}: ${issue.message}`));
      return;
    }
    setInvalid([]);
    await submit({ draft, document: parsed.data, etag });
  };

  const dirty = saved !== null && draft !== null && draftChanged(saved, draft);
  const composing = writing && canEdit && boardState !== 'archived';
  const publishOrArchiveBlocked = saveBlocked || dirty || composing || etag === null;
  const confirmation = useRevisionConfirmation(publishOrArchiveBlocked ? null : etag);

  const archive = async () => {
    if (publishOrArchiveBlocked || !confirmation.open) return;
    if (await command.archive(boardId, etag)) toast.success('Board archived');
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
  const full = items.length >= BOARD_ITEM_LIMIT;
  const classes = documentItemClasses(items.map((item) => item.layout));
  const notes = [
    ...(dirty ? ['Save or cancel the changes before publishing or archiving.'] : []),
    ...(composing ? ['Add or discard the text before publishing or archiving.'] : []),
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
                      <Button disabled={saveBlocked} onClick={() => void save()}>
                        {command.busy ? 'Saving…' : 'Save board'}
                      </Button>
                      <Button
                        variant="ghost"
                        disabled={busy || textSaving || needsReview}
                        onClick={adopt}
                      >
                        Cancel
                      </Button>
                    </>
                  ) : null}
                  <PublicationDialog
                    boardId={boardId}
                    title={board.title}
                    disabled={publishOrArchiveBlocked}
                    describedBy={notes.length ? notesId : undefined}
                  />
                  <BoardAddItem
                    items={items}
                    disabled={archived || full || textSaving}
                    onPlace={append}
                  />
                  <Button
                    variant="outline"
                    disabled={archived || full || writing}
                    onClick={() => setWriting(true)}
                  >
                    Add text
                  </Button>
                  <AlertDialog {...confirmation}>
                    <AlertDialogTrigger asChild>
                      <Button
                        variant="outline"
                        disabled={publishOrArchiveBlocked}
                        aria-describedby={notes.length ? notesId : undefined}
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

        {needsRead && !command.busy ? (
          <Alert variant="warning">
            <AlertDescription layout="row">
              <span className="flex-1">
                Board saved. Reload the saved revision before saving again.
              </span>
              <Button
                variant="outline"
                size="sm"
                disabled={query.isFetching}
                onClick={() => void query.refetch()}
              >
                Retry loading board
              </Button>
            </AlertDescription>
          </Alert>
        ) : null}

        {needsReview && !retry && (!busy || command.conflict) ? (
          <Alert variant="warning">
            <AlertDescription layout="row">
              <span className="flex-1">
                {command.conflict
                  ? command.error
                  : command.receipt
                    ? 'Someone else changed this board after your save.'
                    : 'Someone else changed this board. Nothing was saved.'}
              </span>
              <Button
                variant="outline"
                size="sm"
                disabled={busy || query.isFetching || textSaving}
                onClick={reviewNeedsRead ? () => void query.refetch() : adopt}
              >
                {reviewNeedsRead && !busy ? 'Retry loading board' : 'Review the current board'}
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

        {command.error && !command.conflict ? (
          <Alert variant="error">
            <AlertDescription layout="row">
              <span className="flex-1">{command.error}</span>
              {retry && canEdit ? (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={textSaving}
                  onClick={() => void submit(retry)}
                >
                  Retry save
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
          <label className="block w-fit text-sm">
            <span className="text-muted-foreground mb-1 block text-xs">Title</span>
            <Input
              value={draft.title}
              disabled={archived}
              onChange={(event) => setDraft({ ...draft, title: event.target.value })}
            />
          </label>
        ) : null}

        {items.length === 0 && !composing ? (
          <p className="text-muted-foreground text-sm">
            {canEdit
              ? 'This board holds nothing yet. Add an artifact or text.'
              : 'This board holds nothing yet.'}
          </p>
        ) : (
          <div className={cn(DOCUMENT_GRID, 'mx-auto w-full max-w-3xl gap-10')}>
            {items.map((item, index) => (
              <BoardItemCard
                key={item.itemKey}
                className={classes[index]}
                item={item}
                items={items}
                index={index}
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
                  onLayout: (layout) => patchItem(item.itemKey, { layout }),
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
              <div className="col-span-full">
                <BoardTextCell
                  items={items}
                  held={command.busy || retry !== null}
                  onDiscard={() => setWriting(false)}
                  onSaving={setTextSaving}
                  onComposed={(narrative) => {
                    setWriting(false);
                    append({ ...narrative, kind: 'markdown:v1' });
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
