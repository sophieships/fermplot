'use client';

import { Link } from '@tanstack/react-router';
import { useMemo, useState } from 'react';
import { OptionSelect, type SelectOption } from '@/components/option-select';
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
import { permitsWorkspaceWrite } from '@/features/runs/lib/workspace-role';
import type { ArtifactRead, ArtifactState, DataState } from '@/lib/api/endpoints/artifacts';
import { formatDate, timestampTitle } from '@/lib/format-timestamp';
import type { ArtifactKindName } from '@/lib/validation/artifacts.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { ArtifactAuthoring } from './components/artifact-authoring';
import { useArtifactPages } from './hooks/use-artifacts';
import {
  DATA_STATE_LABELS,
  freshnessBadges,
  KIND_LABELS,
  NOT_PREPARED_LABEL,
  OLDER_DEFINITION_LABEL,
  scopeLabel,
  UNSUPPORTED_LABEL,
} from './lib/artifact-display';
import { refusalMessage } from './lib/artifact-refusals';

/**
 * The two axes the list route does not narrow on. They are applied to the artifacts
 * already loaded, and the page says so rather than presenting a partial scan as a search.
 */
type CaptureFilter = '' | 'older_version' | 'unsupported';

const CAPTURE_OPTIONS: SelectOption<CaptureFilter>[] = [
  { value: '', label: 'Any version' },
  { value: 'older_version', label: OLDER_DEFINITION_LABEL },
  { value: 'unsupported', label: UNSUPPORTED_LABEL },
];

const STATE_OPTIONS: SelectOption<ArtifactState | ''>[] = [
  { value: 'active', label: 'Active' },
  { value: 'archived', label: 'Archived' },
  { value: '', label: 'Any state' },
];

const KIND_OPTIONS: SelectOption<ArtifactKindName | ''>[] = [
  { value: '', label: 'Any kind' },
  ...(Object.keys(KIND_LABELS) as ArtifactKindName[]).map((name) => ({
    value: name,
    label: KIND_LABELS[name],
  })),
];

const DATA_OPTIONS: SelectOption<DataState | ''>[] = [
  { value: '', label: 'Any data' },
  ...(Object.keys(DATA_STATE_LABELS) as DataState[]).map((option) => ({
    value: option,
    label: DATA_STATE_LABELS[option],
  })),
];

function matchesCapture(artifact: ArtifactRead, filter: CaptureFilter): boolean {
  if (filter === '') return true;
  const freshness = artifact.freshness;
  if (!freshness) return false;
  if (filter === 'older_version') return freshness.definition_state === 'older_version';
  return freshness.render_state === 'unsupported';
}

function ArtifactRow({ artifact }: { artifact: ArtifactRead }) {
  const covers = scopeLabel(artifact.scope);
  const kind = Object.hasOwn(KIND_LABELS, artifact.kind)
    ? KIND_LABELS[artifact.kind]
    : 'Unknown artifact kind';
  return (
    <TableRow>
      <TableCell className="min-w-32 align-top break-words whitespace-normal">
        <Link
          to="/artifacts/$id"
          params={{ id: artifact.id }}
          className="hover:underline focus-visible:underline"
        >
          {artifact.title}
        </Link>
        <span className="text-muted-foreground mt-0.5 block text-xs md:hidden">
          {[kind, covers].filter(Boolean).join(' · ')}
        </span>
      </TableCell>
      <TableCell className="hidden align-top md:table-cell">{kind}</TableCell>
      <TableCell className="hidden align-top whitespace-normal md:table-cell">{covers}</TableCell>
      <TableCell className="align-top">
        <span className="flex flex-wrap gap-1">
          {artifact.state !== 'active' && (
            <Badge variant="outline">
              {artifact.state === 'archived' ? 'Archived' : 'Unknown status'}
            </Badge>
          )}
          {artifact.freshness ? (
            freshnessBadges(artifact.freshness).map((badge) => (
              <StatusMetaBadge key={badge.meta.label} meta={badge.meta} title={badge.title} />
            ))
          ) : (
            <Badge variant="outline">{NOT_PREPARED_LABEL}</Badge>
          )}
        </span>
      </TableCell>
      <TableCell className="align-top whitespace-nowrap">
        <time dateTime={artifact.created_at} title={timestampTitle(artifact.created_at)}>
          {formatDate(artifact.created_at)}
        </time>
      </TableCell>
      <TableCell className="hidden align-top whitespace-normal lg:table-cell">
        {artifact.creator.actor_name}
      </TableCell>
    </TableRow>
  );
}

export default function ArtifactsView() {
  const { principal } = useCurrentUser();
  const canCreate = permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician');
  const [state, setState] = useState<ArtifactState | ''>('active');
  const [kind, setKind] = useState<ArtifactKindName | ''>('');
  const [freshness, setFreshness] = useState<DataState | ''>('');
  const [capture, setCapture] = useState<CaptureFilter>('');
  const query = useArtifactPages({
    state: state === '' ? undefined : state,
    kind: kind === '' ? undefined : kind,
    freshness: freshness === '' ? undefined : freshness,
  });

  const loaded = useMemo(() => query.data?.pages.flatMap((page) => page.items) ?? [], [query.data]);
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
          actions={canCreate ? <ArtifactAuthoring /> : undefined}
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

        <div className="grid grid-cols-2 gap-3 sm:flex sm:flex-wrap sm:items-end">
          <label className="min-w-0 text-sm sm:w-40">
            <span className="text-muted-foreground mb-1 block text-xs">State</span>
            <OptionSelect value={state} onChange={setState} options={STATE_OPTIONS} />
          </label>
          <label className="min-w-0 text-sm sm:w-40">
            <span className="text-muted-foreground mb-1 block text-xs">Kind</span>
            <OptionSelect value={kind} onChange={setKind} options={KIND_OPTIONS} />
          </label>
          <label className="min-w-0 text-sm sm:w-44">
            <span className="text-muted-foreground mb-1 block text-xs">Data</span>
            <OptionSelect value={freshness} onChange={setFreshness} options={DATA_OPTIONS} />
          </label>
          <label className="min-w-0 text-sm sm:w-52">
            <span className="text-muted-foreground mb-1 block text-xs">Display</span>
            <OptionSelect value={capture} onChange={setCapture} options={CAPTURE_OPTIONS} />
          </label>
        </div>

        {capture !== '' ? (
          <p className="text-muted-foreground text-xs">
            This narrows the {loaded.length} artifacts loaded so far, not the whole workspace.
          </p>
        ) : null}
        {freshness !== '' ? (
          <p className="text-muted-foreground text-xs">
            A short page that still offers more is a scan in progress, not the end.
          </p>
        ) : null}

        {query.isPending ? (
          <Skeleton className="h-40 w-full" />
        ) : query.data ? (
          <div className="min-h-0 flex-1 overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead scope="col">Title</TableHead>
                  <TableHead scope="col" className="hidden md:table-cell">
                    Kind
                  </TableHead>
                  <TableHead scope="col" className="hidden md:table-cell">
                    Covers
                  </TableHead>
                  <TableHead scope="col">Status</TableHead>
                  <TableHead scope="col">Created</TableHead>
                  <TableHead scope="col" className="hidden lg:table-cell">
                    Created by
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {shown.map((artifact) => (
                  <ArtifactRow key={artifact.id} artifact={artifact} />
                ))}
              </TableBody>
            </Table>
            {shown.length === 0 && !query.error ? (
              <p className="text-muted-foreground py-6 text-sm">
                {query.hasNextPage
                  ? 'No artifact matched in the pages read so far. Load more to keep looking.'
                  : narrowed
                    ? 'No artifact in this workspace matches these filters.'
                    : 'No artifact has been saved in this workspace yet.'}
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
