'use client';

import { Link } from '@tanstack/react-router';
import { useMemo, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge, StatusMetaBadge } from '@/components/ui/badge';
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
import { Label } from '@/components/ui/label';
import { Skeleton } from '@/components/ui/skeleton';
import { useArtifactPages } from '@/features/artifacts/hooks/use-artifacts';
import {
  freshnessBadges,
  KIND_LABELS,
  NOT_PREPARED_LABEL,
} from '@/features/artifacts/lib/artifact-display';
import type { ArtifactRead } from '@/lib/api/endpoints/artifacts';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { formatDate } from '@/lib/format-timestamp';
import { ArtifactPayloadSchema } from '@/lib/validation/artifacts.schema';
import type { BoardCitationWrite } from '@/lib/validation/boards.schema';
import { refusalMessage } from '../lib/board-display';
import { type DraftItem, NARRATIVE_KIND, rebindCitations } from '../lib/board-document';

export interface PlacedArtifact {
  artifactId: string;
  kind: ArtifactRead['kind'];
  title: string;
  materializationId: string;
  citations: BoardCitationWrite[];
}

/**
 * Place a saved artifact on this board. An artifact with no evidence yet cannot be
 * placed, and a narrative is placed only when every citation its saved payload froze
 * resolves to an item already on this board.
 */
export function BoardAddItem({
  items,
  disabled,
  onPlace,
}: {
  items: readonly DraftItem[];
  disabled: boolean;
  onPlace: (placed: PlacedArtifact) => void;
}) {
  const [open, setOpen] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const query = useArtifactPages({ state: 'active' });
  const loaded = useMemo(() => query.data?.pages.flatMap((page) => page.items) ?? [], [query.data]);
  const needle = search.trim().toLowerCase();
  const shown = useMemo(
    () =>
      needle === ''
        ? loaded
        : loaded.filter((artifact) => artifact.title.toLowerCase().includes(needle)),
    [loaded, needle]
  );
  const placed = new Set(items.map((item) => item.artifactId));

  const place = async (artifact: ArtifactRead) => {
    setFailure(null);
    if (!Object.hasOwn(KIND_LABELS, artifact.kind)) {
      setFailure('Unknown artifact kind');
      return;
    }
    if (artifact.head_materialization_id === null) return;
    if (artifact.kind !== NARRATIVE_KIND) {
      setOpen(false);
      onPlace({
        artifactId: artifact.id,
        kind: artifact.kind,
        title: artifact.title,
        materializationId: artifact.head_materialization_id,
        citations: [],
      });
      return;
    }
    setBusy(artifact.id);
    try {
      const saved = await artifactsAPI.get(artifact.id);
      const head = saved.data.head_materialization;
      const payload = ArtifactPayloadSchema.safeParse(head?.payload);
      if (!head || !payload.success || payload.data.kind !== NARRATIVE_KIND) {
        setFailure('This build cannot read that narrative’s citations, so it was not placed.');
        return;
      }
      const bound = rebindCitations(payload.data.citations, items, '');
      if (!bound.rebound) {
        setFailure(bound.reason);
        return;
      }
      setOpen(false);
      onPlace({
        artifactId: artifact.id,
        kind: artifact.kind,
        title: artifact.title,
        materializationId: head.id,
        citations: bound.citations,
      });
    } catch (error) {
      setFailure(refusalMessage(error, 'That artifact could not be read, so it was not placed.'));
    } finally {
      setBusy(null);
    }
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="outline" disabled={disabled}>
          Add artifact
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90svh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>Add a saved artifact</DialogTitle>
          <DialogDescription className="sr-only">
            The saved artifacts you can place on this board.
          </DialogDescription>
        </DialogHeader>

        {failure ? (
          <Alert variant="error">
            <AlertDescription>{failure}</AlertDescription>
          </Alert>
        ) : null}

        {query.error ? (
          <LoadError error={query.error} onRetry={() => void query.refetch()} />
        ) : null}

        {query.isPending ? <Skeleton className="h-40 w-full" /> : null}

        {!query.isPending && !query.error && loaded.length === 0 ? (
          <p className="text-muted-foreground text-sm">
            No artifact has been saved in this workspace yet.
          </p>
        ) : null}

        {loaded.length > 0 ? (
          <div className="space-y-1">
            <Label htmlFor="board-artifact-search" className="text-xs">
              Search
            </Label>
            <Input
              id="board-artifact-search"
              type="search"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
            {needle !== '' && query.hasNextPage ? (
              <p className="text-muted-foreground text-xs">
                This searches the {loaded.length} artifacts loaded so far; load more to search the
                rest.
              </p>
            ) : null}
          </div>
        ) : null}

        {loaded.length > 0 && shown.length === 0 ? (
          <p className="text-muted-foreground text-sm">No artifact matches that search.</p>
        ) : null}

        <ul className="space-y-2">
          {shown.map((artifact) => {
            const knownKind = Object.hasOwn(KIND_LABELS, artifact.kind);
            const already = placed.has(artifact.id);
            const noEvidence = artifact.head_materialization_id === null;
            return (
              <li key={artifact.id} className="rounded-md border p-3">
                <Link
                  to="/artifacts/$id"
                  params={{ id: artifact.id }}
                  target="_blank"
                  rel="noreferrer"
                  title={artifact.title}
                  className="block truncate font-medium hover:underline focus-visible:underline"
                >
                  {artifact.title}
                </Link>
                <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1">
                  <span className="text-muted-foreground text-xs">
                    {knownKind ? KIND_LABELS[artifact.kind] : 'Unknown artifact kind'} ·{' '}
                    <time dateTime={artifact.created_at}>
                      {formatDate(artifact.created_at, artifact.created_at)}
                    </time>{' '}
                    · {artifact.creator.actor_name}
                  </span>
                  {artifact.freshness
                    ? freshnessBadges(artifact.freshness).map((badge) => (
                        <StatusMetaBadge
                          key={badge.meta.label}
                          meta={badge.meta}
                          title={badge.title}
                        />
                      ))
                    : null}
                  {noEvidence ? <Badge variant="outline">{NOT_PREPARED_LABEL}</Badge> : null}
                  {already ? <Badge variant="outline">Already on this board</Badge> : null}
                  <Button
                    size="sm"
                    variant="outline"
                    className="ml-auto"
                    disabled={!knownKind || already || noEvidence || busy !== null}
                    onClick={() => void place(artifact)}
                  >
                    {busy === artifact.id ? 'Reading…' : 'Add'}
                  </Button>
                </div>
              </li>
            );
          })}
        </ul>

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
      </DialogContent>
    </Dialog>
  );
}
