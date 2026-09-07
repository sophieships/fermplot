'use client';

import { useState } from 'react';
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
import { Skeleton } from '@/components/ui/skeleton';
import { freshnessBadges, KIND_LABELS } from '@/features/artifacts/lib/artifact-display';
import { useArtifactPages } from '@/features/artifacts/hooks/use-artifacts';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { ArtifactPayloadSchema, type ArtifactRead } from '@/lib/validation/artifacts.schema';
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
  const query = useArtifactPages({ state: 'active' });
  const loaded = query.data?.pages.flatMap((page) => page.items) ?? [];
  const placed = new Set(items.map((item) => item.artifactId));

  const place = async (artifact: ArtifactRead) => {
    setFailure(null);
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
      <DialogContent className="max-h-[90svh] max-w-3xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Add a saved artifact</DialogTitle>
          <DialogDescription>
            A board holds arrangement, not evidence. Placing an artifact shows what it already
            holds; removing it later never deletes it.
          </DialogDescription>
        </DialogHeader>

        {failure ? (
          <Alert variant="error">
            <AlertDescription>{failure}</AlertDescription>
          </Alert>
        ) : null}

        {query.isPending ? <Skeleton className="h-40 w-full" /> : null}

        {!query.isPending && loaded.length === 0 ? (
          <p className="text-muted-foreground text-sm">
            No artifact has been saved in this workspace yet.
          </p>
        ) : null}

        <ul className="space-y-2">
          {loaded.map((artifact) => {
            const already = placed.has(artifact.id);
            const noEvidence = artifact.head_materialization_id === null;
            return (
              <li
                key={artifact.id}
                className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border p-3"
              >
                <span className="min-w-0 flex-1">
                  <span className="block font-medium">{artifact.title}</span>
                  <span className="text-muted-foreground text-xs">{KIND_LABELS[artifact.kind]}</span>
                </span>
                {artifact.freshness
                  ? freshnessBadges(artifact.freshness).map((badge) => (
                      <StatusMetaBadge key={badge.meta.label} meta={badge.meta} title={badge.title} />
                    ))
                  : null}
                {noEvidence ? <Badge variant="outline">No saved evidence yet</Badge> : null}
                {already ? <Badge variant="outline">Already on this board</Badge> : null}
                <Button
                  size="sm"
                  variant="outline"
                  disabled={already || noEvidence || busy !== null}
                  onClick={() => void place(artifact)}
                >
                  {busy === artifact.id ? 'Reading…' : 'Add'}
                </Button>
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
