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
} from '@/lib/validation/artifacts.schema';
import { ArtifactAuthoring } from './components/artifact-authoring';
import { freshnessBadges, KIND_LABELS } from './lib/artifact-display';
import { useArtifactPages } from './hooks/use-artifacts';

type FreshnessFilter = 'all' | 'fresh' | 'stale' | 'unavailable' | 'older_version' | 'unsupported';

const FRESHNESS_OPTIONS: { value: FreshnessFilter; label: string }[] = [
  { value: 'all', label: 'Any freshness' },
  { value: 'fresh', label: 'Fresh data' },
  { value: 'stale', label: 'Stale data' },
  { value: 'unavailable', label: 'Unavailable data' },
  { value: 'older_version', label: 'Older definition' },
  { value: 'unsupported', label: 'Unsupported payload' },
];

function matchesFreshness(artifact: ArtifactRead, filter: FreshnessFilter): boolean {
  if (filter === 'all') return true;
  const freshness = artifact.freshness;
  if (!freshness) return false;
  if (filter === 'older_version') return freshness.definition_state === 'older_version';
  if (filter === 'unsupported') return freshness.render_state === 'unsupported';
  return freshness.data_state === filter;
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
  const [freshness, setFreshness] = useState<FreshnessFilter>('all');
  const query = useArtifactPages(state === '' ? undefined : state);

  const loaded = useMemo(
    () => query.data?.pages.flatMap((page) => page.items) ?? [],
    [query.data]
  );
  const shown = useMemo(
    () =>
      loaded.filter(
        (artifact) =>
          (kind === '' || artifact.kind === kind) && matchesFreshness(artifact, freshness)
      ),
    [freshness, kind, loaded]
  );
  const filtered = kind !== '' || freshness !== 'all';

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
              Could not load artifacts:{' '}
              {query.error instanceof Error ? query.error.message : 'unknown failure'}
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
            <span className="text-muted-foreground mb-1 block text-xs">Freshness</span>
            <select
              className={designSelectClass}
              value={freshness}
              onChange={(event) => setFreshness(event.target.value as FreshnessFilter)}
            >
              {FRESHNESS_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
        </div>

        {filtered ? (
          <p className="text-muted-foreground text-xs">
            Kind and freshness narrow the {loaded.length} artifacts loaded so far; the server
            pages by state alone, so load more pages to widen the search.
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
                {loaded.length === 0
                  ? 'No artifact has been saved in this workspace yet.'
                  : 'No loaded artifact matches these filters.'}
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
