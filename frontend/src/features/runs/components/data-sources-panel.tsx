import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { lazy, Suspense, useState } from 'react';
import { ClockReviewNote } from '@/components/clock-review-note';
import { ImportOmissions } from '@/components/import-omissions';
import { LoadError } from '@/components/load-error';
import { TablePagination } from '@/components/table-pagination';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import type { RunDataSource, RunDataSourceListResponse } from '@/lib/api/endpoints/data-sources';
import { dataSourcesAPI } from '@/lib/api/endpoints/data-sources';
import { formatTimestamp, timestampTitle } from '@/lib/format-timestamp';
import { profileRepairLink } from '@/lib/profile-repair-link';
import { runKeys } from '@/lib/run-query-keys';
import { humanizeCode } from '@/lib/status';
import type { DataRevision } from '@/lib/validation/common.schema';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';
import { useClockAlignmentCommand } from '../hooks/use-clock-alignment-command';
import { ALIGNMENT_DENIED } from '../lib/run-write';

const SOURCES_PAGE_SIZE = 100;
const SourceActions = lazy(async () => ({
  default: (await import('@/components/source-actions')).SourceActions,
}));

interface DataSourcesPanelProps {
  runId: string;
  onRunDataChanged: (dataRevision: DataRevision) => void;
}

function sourceLabel(source: RunDataSource): string {
  return source.filename ?? source.source_name ?? humanizeCode(source.source_type);
}

function alignable(source: RunDataSource): boolean {
  return !source.removed && source.origin_provenance === 'relative_frame';
}

function ClockAlignmentControl({
  source,
  disabled,
  onChange,
}: {
  source: RunDataSource;
  disabled: boolean;
  onChange: (aligned: boolean) => void;
}) {
  const id = `clock-alignment-${source.id}`;
  const alignment = source.clock_alignment;
  if (alignment && alignment.kind !== 'run_zero') {
    return <span className="text-muted-foreground">Unknown clock alignment</span>;
  }
  return (
    <div className="flex items-start gap-2">
      <Checkbox
        id={id}
        checked={alignment !== null}
        disabled={disabled}
        onCheckedChange={(checked) => onChange(checked === true)}
        className="mt-0.5"
      />
      <div className="space-y-0.5">
        <Label htmlFor={id}>Elapsed time 0 h is the run&apos;s zero</Label>
        {alignment && (
          <p
            className="text-xs text-muted-foreground"
            title={timestampTitle(alignment.declared_at)}
          >
            Declared by {alignment.actor_name}, {formatTimestamp(alignment.declared_at)}
          </p>
        )}
      </div>
    </div>
  );
}

export function DataSourcesPanel({ runId, onRunDataChanged }: DataSourcesPanelProps) {
  const { scopeKey, principal } = useCurrentUser();
  const [offset, setOffset] = useState(0);
  const command = useClockAlignmentCommand(runId);
  const canWrite = permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician');
  const sources = useQuery<RunDataSourceListResponse>({
    refetchInterval: ({ state }) =>
      state.data?.data_sources.some((item) => item.replacing) ? 2000 : false,
    queryKey: runKeys.dataSources(scopeKey, runId, offset),
    queryFn: ({ signal }) =>
      dataSourcesAPI.listForRun(runId, { limit: SOURCES_PAGE_SIZE, offset }, { signal }),
  });

  async function align(source: RunDataSource, aligned: boolean) {
    const receipt = aligned ? await command.declare(source.id) : await command.withdraw(source.id);
    if (receipt) onRunDataChanged(receipt.result.data_revision);
  }

  const rows = sources.data?.data_sources ?? [];
  const anyAlignable = rows.some(alignable);
  return (
    <Card>
      <CardHeader>
        <CardTitle>Data sources</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        {command.error && (
          <p role="alert" className="text-sm text-destructive">
            {command.error}
          </p>
        )}
        {!canWrite && anyAlignable && (
          <p className="text-sm text-muted-foreground">{ALIGNMENT_DENIED}</p>
        )}
        {sources.error && (
          <LoadError error={sources.error} onRetry={() => void sources.refetch()} />
        )}
        {sources.isPending ? (
          <Skeleton className="h-24 w-full" />
        ) : !sources.data ? null : rows.length === 0 && offset === 0 ? (
          <div className="py-8 text-center text-sm text-muted-foreground">
            No data sources recorded for this run.
          </div>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>File</TableHead>
                <TableHead>Profile</TableHead>
                <TableHead>Clock alignment</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((source) => (
                <TableRow key={source.id} id={`data-source-${source.id}`}>
                  <TableCell className="font-medium">
                    <div className="flex flex-wrap items-center gap-2">
                      {sourceLabel(source)}
                      {source.removed && <Badge variant="outline">Removed</Badge>}
                      {source.replacing && <span role="status">Importing the new version…</span>}
                      {source.replacement_error && (
                        <span role="alert">
                          The new version could not be imported. {source.replacement_error}
                        </span>
                      )}
                      {source.filename && !source.replacing && (
                        <Suspense fallback={<Skeleton className="h-8" />}>
                          <SourceActions
                            runId={runId}
                            id={source.id}
                            filename={source.filename}
                            removed={source.removed}
                            failed={!!source.replacement_error}
                            events={source.source_kind === 'events'}
                            timeseries={source.source_kind === 'timeseries'}
                            onChanged={onRunDataChanged}
                          />
                        </Suspense>
                      )}
                      {source.rules_stale &&
                        source.source_profile &&
                        source.channel_rules_revision_id && (
                          <Badge asChild={canWrite} variant="status" tone="caution">
                            {canWrite ? (
                              <Link
                                className="hover:underline focus-visible:underline"
                                {...profileRepairLink(
                                  source.source_profile.id,
                                  source.channel_rules_revision_id
                                )}
                              >
                                Rules out of date
                              </Link>
                            ) : (
                              'Rules out of date'
                            )}
                          </Badge>
                        )}
                    </div>
                    <ClockReviewNote review={source.clock_review} />
                    <ImportOmissions
                      groups={source.omissions}
                      load={async (start) => {
                        const page = await dataSourcesAPI.listForRun(runId, {
                          limit: SOURCES_PAGE_SIZE,
                          offset,
                          omission_offset: start,
                        });
                        return page.data_sources.find((item) => item.id === source.id)?.omissions;
                      }}
                    />
                  </TableCell>
                  <TableCell>
                    {source.source_profile && (
                      <Link
                        to="/data-library/source-profiles/$id"
                        params={{ id: source.source_profile.id }}
                        className="hover:underline focus-visible:underline"
                      >
                        {source.source_profile.name}, revision{' '}
                        {source.source_profile.revision.revision_number}
                      </Link>
                    )}
                  </TableCell>
                  <TableCell>
                    {alignable(source) && (
                      <ClockAlignmentControl
                        source={source}
                        disabled={!canWrite || command.busy}
                        onChange={(aligned) => void align(source, aligned)}
                      />
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        <TablePagination
          offset={offset}
          limit={SOURCES_PAGE_SIZE}
          total={sources.data?.total ?? 0}
          onOffsetChange={setOffset}
          label="Data source pages"
        />
      </CardContent>
    </Card>
  );
}
