'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useMemo, useState } from 'react';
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
import { designSelectClass } from '@/features/experiments/lib/design-utils';
import { permitsWorkspaceWrite } from '@/features/runs/lib/workspace-role';
import { getApiErrorMessage } from '@/lib/error-utils';
import { useCurrentUser } from '@/providers/auth-provider';
import type { BoardMode, BoardRead, BoardState } from '@/lib/validation/boards.schema';
import { authorshipLabel, authorshipNote, MODE_LABELS } from './lib/board-display';
import { useBoardPages, useTemplateTitle } from './hooks/use-boards';
import { useBoardCommand } from './hooks/use-board-command';

function NewBoard() {
  const router = useRouter();
  const command = useBoardCommand(null);
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState('');
  const [mode, setMode] = useState<BoardMode>('document');

  const create = async () => {
    const receipt = await command.create({ title: title.trim(), mode, items: [] });
    if (receipt) {
      setOpen(false);
      router.push(`/boards/${receipt.result.id}`);
    }
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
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
          <select
            className={designSelectClass}
            value={mode}
            onChange={(event) => setMode(event.target.value as BoardMode)}
          >
            {(['document', 'grid'] as const).map((option) => (
              <option key={option} value={option}>
                {MODE_LABELS[option]}
              </option>
            ))}
          </select>
        </label>
        {command.error ? (
          <Alert variant="error">
            <AlertDescription>{command.error}</AlertDescription>
          </Alert>
        ) : null}
        <div className="flex flex-wrap gap-2">
          <Button disabled={title.trim() === '' || command.busy} onClick={() => void create()}>
            {command.busy ? 'Creating…' : 'Create board'}
          </Button>
          <Button variant="ghost" onClick={() => setOpen(false)}>
            Cancel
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
        <Link href={`/boards/${board.id}`} className="hover:underline focus-visible:underline">
          {board.title}
        </Link>
      </TableCell>
      <TableCell className="align-top">{MODE_LABELS[board.mode]}</TableCell>
      <TableCell className="text-right align-top font-mono tabular-nums">
        {board.item_count}
      </TableCell>
      <TableCell className="align-top">
        <span className="flex flex-wrap gap-1">
          {board.state === 'archived' ? <Badge variant="outline">Archived</Badge> : null}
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
                  <Link href="/templates">Start from a template</Link>
                </Button>
                <NewBoard />
              </div>
            ) : undefined
          }
        />

        {query.error ? (
          <Alert variant="error" className="flex shrink-0 items-center gap-3">
            <AlertDescription className="flex-1">
              Could not load boards:{' '}
              {getApiErrorMessage(query.error)}
            </AlertDescription>
            <Button variant="outline" size="sm" onClick={() => void query.refetch()}>
              Retry
            </Button>
          </Alert>
        ) : null}

        <label className="text-sm">
          <span className="text-muted-foreground mb-1 block text-xs">State</span>
          <select
            className={designSelectClass}
            value={state}
            onChange={(event) => setState(event.target.value as BoardState | '')}
          >
            <option value="active">Active</option>
            <option value="archived">Archived</option>
            <option value="">Any state</option>
          </select>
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
              <p className="text-muted-foreground py-6 text-sm">
                {EMPTY_SENTENCES[state]}
              </p>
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
