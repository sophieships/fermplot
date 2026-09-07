'use client';

import Link from 'next/link';
import { useMemo, useState } from 'react';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge, StatusMetaBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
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
import type {
  ArtifactKindName,
  ArtifactRead,
  ArtifactState,
  DataState,
} from '@/lib/validation/artifacts.schema';
import { ArtifactAuthoring } from './components/artifact-authoring';
import { freshnessBadges, KIND_LABELS } from './lib/artifact-display';
import { refusalMessage } from './lib/artifact-refusals';
import { useArtifactPages } from './hooks/use-artifacts';

const DATA_STATE_OPTIONS: { value: DataState; label: string }[] = [
  { value: 'fresh', label: 'Fresh data' },
  { value: 'stale', label: 'Stale data' },
  { value: 'unavailable', label: 'Unavailable data' },
];

/**
 * The two axes the list route does not narrow on. They are applied to the artifacts
 * already loaded, and the page says so rather than presenting a partial scan as a search.
 */
type CaptureFilter = '' | 'older_version' | 'unsupported';

const CAPTURE_OPTIONS: { value: CaptureFilter; label: string }[] = [
  { value: '', label: 'Any definition' },
  { value: 'older_version', label: 'Older definition' },
  { value: 'unsupported', label: 'Unsupported payload' },
];

function matchesCapture(artifact: ArtifactRead, filter: CaptureFilter): boolean {
  if (filter === '') return true;
  const freshness = artifact.freshness;
  if (!freshness) return false;
  if (filter === 'older_version') return freshness.definition_state === 'older_version';
  return freshness.render_state === 'unsupported';
}

function ArtifactRow({ artifact }: { artifact: ArtifactRead }) {
  return (
    <TableRow>
      <TableCell className="align-top">
        <Link
          href={`/artifacts/${artifact.id}`}
          className="hover:underline focus-visible:underline"
        >
          {artifact.title}
        </Link>
        <span className="text-muted-foreground mt-1 block text-xs break-all">{artifact.id}</span>
      </TableCell>
      <TableCell className="align-top">{KIND_LABELS[artifact.kind]}</TableCell>
      <TableCell className="align-top">
        <span className="flex flex-wrap gap-1">
          {artifact.state === 'archived' ? <Badge variant="outline">Archived</Badge> : null}
          {artifact.freshness ? (
            freshnessBadges(artifact.freshness).map((badge) => (
              <StatusMetaBadge key={badge.meta.label} meta={badge.meta} title={badge.title} />
            ))
          ) : (
            <Badge variant="outline">No evidence yet</Badge>
          )}
        </span>
      </TableCell>
      <TableCell className="text-right align-top font-mono tabular-nums">
        {artifact.version_count}
      </TableCell>
      <TableCell className="align-top">{artifact.creator.actor_name}</TableCell>
    </TableRow>
  );
}

export default function ArtifactsView() {
  const [state, setState] = useState<ArtifactState | ''>('active');
  const [kind, setKind] = useState<ArtifactKindName | ''>('');
  const [freshness, setFreshness] = useState<DataState | ''>('');
  const [capture, setCapture] = useState<CaptureFilter>('');
  const query = useArtifactPages({
    state: state === '' ? undefined : state,
    kind: kind === '' ? undefined : kind,
    freshness: freshness === '' ? undefined : freshness,
  });

  const loaded = useMemo(
    () => query.data?.pages.flatMap((page) => page.items) ?? [],
    [query.data]
  );
  const shown = useMemo(
    () => loaded.filter((artifact) => matchesCapture(artifact, capture)),
    [capture, loaded]
  );
  const narrowed = state === 'archived' || kind !== '' || freshness !== '' || capture !== '';

  return (
    <PageContainer fill>
      <div className="flex min-h-0 flex-1 flex-col gap-4">
        <PageHeader
          className="shrink-0"
          title="Artifacts"
          actions={<ArtifactAuthoring />}
          description="Saved evidence: every artifact keeps the exact numbers it was captured from."
        />

        {query.error ? (
          <Alert variant="error" className="flex shrink-0 items-center gap-3">
            <AlertDescription className="flex-1">
              {refusalMessage(query.error, 'This listing was refused.') ??
                'The artifacts could not be loaded.'}
            </AlertDescription>
            <Button variant="outline" size="sm" onClick={() => void query.refetch()}>
              Retry
            </Button>
          </Alert>
        ) : null}

        <div className="flex flex-wrap items-end gap-3">
          <label className="text-sm">
            <span className="text-muted-foreground mb-1 block text-xs">State</span>
            <select
              className={designSelectClass}
              value={state}
              onChange={(event) => setState(event.target.value as ArtifactState | '')}
            >
              <option value="active">Active</option>
              <option value="archived">Archived</option>
              <option value="">Any state</option>
            </select>
          </label>
          <label className="text-sm">
            <span className="text-muted-foreground mb-1 block text-xs">Kind</span>
            <select
              className={designSelectClass}
              value={kind}
              onChange={(event) => setKind(event.target.value as ArtifactKindName | '')}
            >
              <option value="">Any kind</option>
              {(Object.keys(KIND_LABELS) as ArtifactKindName[]).map((name) => (
                <option key={name} value={name}>
                  {KIND_LABELS[name]}
                </option>
              ))}
            </select>
          </label>
          <label className="text-sm">
            <span className="text-muted-foreground mb-1 block text-xs">Data freshness</span>
            <select
              className={designSelectClass}
              value={freshness}
              onChange={(event) => setFreshness(event.target.value as DataState | '')}
            >
              <option value="">Any freshness</option>
              {DATA_STATE_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <label className="text-sm">
            <span className="text-muted-foreground mb-1 block text-xs">Definition</span>
            <select
              className={designSelectClass}
              value={capture}
              onChange={(event) => setCapture(event.target.value as CaptureFilter)}
            >
              {CAPTURE_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
        </div>

        {capture !== '' ? (
          <p className="text-muted-foreground text-xs">
            Definition and rendering are not stored columns, so this narrows the{' '}
            {loaded.length} artifacts loaded so far rather than the whole workspace. Load more
            pages to widen it.
          </p>
        ) : null}
        {freshness !== '' ? (
          <p className="text-muted-foreground text-xs">
            Freshness is computed per artifact, so the server examines a bounded window per
            request: a short page that still offers more is a scan in progress, not the end.
          </p>
        ) : null}

        {query.isPending ? (
          <Skeleton className="h-40 w-full" />
        ) : (
          <div className="min-h-0 flex-1 overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead scope="col">Title</TableHead>
                  <TableHead scope="col">Kind</TableHead>
                  <TableHead scope="col">Freshness</TableHead>
                  <TableHead scope="col" className="text-right">
                    Versions
                  </TableHead>
                  <TableHead scope="col">Created by</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {shown.map((artifact) => (
                  <ArtifactRow key={artifact.id} artifact={artifact} />
                ))}
              </TableBody>
            </Table>
            {shown.length === 0 ? (
              <p className="text-muted-foreground py-6 text-sm">
                {query.hasNextPage
                  ? 'No artifact matched in the pages read so far. Load more to keep looking.'
                  : narrowed
                    ? 'No artifact in this workspace matches these filters.'
                    : 'No artifact has been saved in this workspace yet.'}
              </p>
            ) : null}
          </div>
        )}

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
