'use client';

import { Link, useNavigate } from '@tanstack/react-router';
import { useMemo, useState } from 'react';
import { OptionSelect } from '@/components/option-select';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { permitsWorkspaceWrite } from '@/features/runs/lib/workspace-role';
import type { BoardRead, BoardState } from '@/lib/api/endpoints/boards';
import { getApiErrorMessage } from '@/lib/error-utils';
import type { BoardMode } from '@/lib/validation/boards.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { useBoardCommand } from './hooks/use-board-command';
import { useBoardPages, useTemplateTitle } from './hooks/use-boards';
import { authorshipLabel, authorshipNote, MODE_LABELS } from './lib/board-display';

function NewBoard() {
  const navigate = useNavigate();
  const command = useBoardCommand(null);
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState('');
  const [mode, setMode] = useState<BoardMode>('document');

  const receiptResult = command.receipt?.result;
  const linkUnavailable = receiptResult && receiptResult.kind !== 'board';
  const changeOpen = (next: boolean) => {
    if (!next && linkUnavailable) command.reset();
    setOpen(next);
  };

  const create = async () => {
    const receipt = await command.create({ title: title.trim(), mode, items: [] });
    if (receipt?.result.kind === 'board') {
      setOpen(false);
      void navigate({ to: '/boards/$id', params: { id: receipt.result.id } });
    }
  };

  return (
    <Dialog open={open} onOpenChange={changeOpen}>
      <DialogTrigger asChild>
        <Button variant="cta">New board</Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>New board</DialogTitle>
          <DialogDescription className="sr-only">Form to create a board.</DialogDescription>
        </DialogHeader>
        <label className="block text-sm">
          <span className="text-muted-foreground mb-1 block text-xs">Title</span>
          <Input value={title} onChange={(event) => setTitle(event.target.value)} />
        </label>
        <label className="block text-sm">
          <span className="text-muted-foreground mb-1 block text-xs">Arrangement</span>
          <OptionSelect
            value={mode}
            onChange={setMode}
            options={(['document', 'grid'] as const).map((option) => ({
              value: option,
              label: MODE_LABELS[option],
            }))}
          />
        </label>
        {command.error ? (
          <Alert variant="error">
            <AlertDescription>{command.error}</AlertDescription>
          </Alert>
        ) : null}
        {linkUnavailable && <p role="status">Board created. The board link is unavailable.</p>}
        <div className="flex flex-wrap gap-2">
          <Button
            disabled={title.trim() === '' || command.busy || linkUnavailable}
            onClick={() => void create()}
          >
            {command.busy ? 'Creating…' : 'Create board'}
          </Button>
          <Button variant="ghost" onClick={() => changeOpen(false)}>
            {linkUnavailable ? 'Close' : 'Cancel'}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function BoardRow({
  board,
  templateTitle,
}: {
  board: BoardRead;
  templateTitle: (key: string) => string | null;
}) {
  const template = board.template ? templateTitle(board.template.key) : null;
  return (
    <TableRow>
      <TableCell className="align-top">
        <Link
          to="/boards/$id"
          params={{ id: board.id }}
          className="hover:underline focus-visible:underline"
        >
          {board.title}
        </Link>
      </TableCell>
      <TableCell className="align-top">
        {Object.hasOwn(MODE_LABELS, board.mode) ? MODE_LABELS[board.mode] : 'Unknown mode'}
      </TableCell>
      <TableCell className="text-right align-top font-mono tabular-nums">
        {board.item_count}
      </TableCell>
      <TableCell className="align-top">
        <span className="flex flex-wrap gap-1">
          {board.state !== 'active' && (
            <Badge variant="outline">
              {board.state === 'archived' ? 'Archived' : 'Unknown status'}
            </Badge>
          )}
          <Badge variant="outline" title={authorshipNote(board.creator)}>
            {authorshipLabel(board.authorship, board.creator)}
          </Badge>
          {template ? <Badge variant="outline">From {template}</Badge> : null}
        </span>
      </TableCell>
      <TableCell className="align-top">{board.creator.actor_name}</TableCell>
    </TableRow>
  );
}

const EMPTY_SENTENCES: Record<BoardState | '', string> = {
  active: 'No active boards.',
  archived: 'No archived boards.',
  '': 'No board has been created in this workspace yet.',
};

export default function BoardsView() {
  const { principal } = useCurrentUser();
  const canCreate = permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician');
  const [state, setState] = useState<BoardState | ''>('active');
  const query = useBoardPages(state === '' ? undefined : state);
  const boards = useMemo(() => query.data?.pages.flatMap((page) => page.items) ?? [], [query.data]);
  const templateTitle = useTemplateTitle(boards.some((board) => Boolean(board.template)));

  return (
    <PageContainer fill>
      <div className="flex min-h-0 flex-1 flex-col gap-4">
        <PageHeader
          className="shrink-0"
          title="Boards"
          actions={
            canCreate ? (
              <div className="flex flex-wrap gap-2">
                <Button variant="outline" asChild>
                  <Link to="/templates">Start from a template</Link>
                </Button>
                <NewBoard />
              </div>
            ) : undefined
          }
        />

        {query.error ? (
          <Alert variant="error" className="flex shrink-0 items-center gap-3">
            <AlertDescription className="flex-1">
              Could not load boards: {getApiErrorMessage(query.error)}
            </AlertDescription>
            <Button variant="outline" size="sm" onClick={() => void query.refetch()}>
              Retry
            </Button>
          </Alert>
        ) : null}

        <label className="w-40 text-sm">
          <span className="text-muted-foreground mb-1 block text-xs">State</span>
          <OptionSelect
            value={state}
            onChange={setState}
            options={[
              { value: 'active', label: 'Active' },
              { value: 'archived', label: 'Archived' },
              { value: '', label: 'Any state' },
            ]}
          />
        </label>

        {query.isPending ? (
          <Skeleton className="h-40 w-full" />
        ) : query.data ? (
          <div className="min-h-0 flex-1 overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead scope="col">Title</TableHead>
                  <TableHead scope="col">Arrangement</TableHead>
                  <TableHead scope="col" className="text-right">
                    Items
                  </TableHead>
                  <TableHead scope="col">State</TableHead>
                  <TableHead scope="col">Created by</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {boards.map((board) => (
                  <BoardRow key={board.id} board={board} templateTitle={templateTitle} />
                ))}
              </TableBody>
            </Table>
            {boards.length === 0 && !query.error ? (
              <p className="text-muted-foreground py-6 text-sm">{EMPTY_SENTENCES[state]}</p>
            ) : null}
          </div>
        ) : null}

        {query.hasNextPage ? (
          <Button
            variant="outline"
            size="sm"
            className="self-start"
            disabled={query.isFetchingNextPage}
            onClick={() => void query.fetchNextPage()}
          >
            {query.isFetchingNextPage ? 'Loading…' : 'Load more'}
          </Button>
        ) : null}
      </div>
    </PageContainer>
  );
}
