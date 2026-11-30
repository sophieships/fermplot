'use client';

import {
  IconArrowDown,
  IconArrowsSort,
  IconArrowUp,
  IconChevronRight,
  IconPlus,
} from '@tabler/icons-react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { QualityBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import type { Censoring } from '@/lib/api/endpoints/samples';
import {
  type AssayResultRead,
  assayResultsAPI,
  type SampleRead,
  samplesAPI,
} from '@/lib/api/endpoints/samples';
import { getApiErrorMessage } from '@/lib/error-utils';
import { formatAssayValue } from '@/lib/format-measurement';
import { formatTimestamp } from '@/lib/format-timestamp';
import { cn } from '@/lib/utils';
import type { DataRevision } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { useNarrowContainer } from '../hooks/use-narrow-container';
import { NARROW_CONTAINER_WIDTH } from '../lib/narrow-container';
import { runKeys } from '../lib/query-keys';
import { permitsWorkspaceWrite } from '../lib/workspace-role';
import { AssayEntryForm } from './assay-entry-form';

const TABLE_PAGE_SIZE = 100;
const NO_SAMPLES: SampleRead[] = [];
const NO_RESULTS: AssayResultRead[] = [];

// Applied to the heads and every body cell: hiding the heads alone would put every header
// label from Method rightwards over a column it does not name.
const SECONDARY_COLUMN = 'hidden md:table-cell';

interface AssaysTabProps {
  runId: string;
  onAssaysChanged: (dataRevision: DataRevision) => void;
}

type SortKey = 'sample' | 'time' | 'analyte' | 'value' | 'quality' | 'created';
type SortDir = 'asc' | 'desc';

const SORT_LABELS: Record<SortKey, string> = {
  sample: 'Sample',
  time: 'Time (h)',
  analyte: 'Analyte',
  value: 'Value',
  quality: 'Quality',
  created: 'Created',
};

interface AssayRow {
  id: string;
  sampleCode: string;
  sampleTime: number | null;
  analyte: string;
  valueNumeric: number | null;
  censoring: Censoring | null;
  valueText: string | null;
  unit: string | null;
  canonicalValue: number | null;
  canonicalUnit: string | null;
  method: string | null;
  dilution: number | null;
  quality: AssayResultRead['quality'];
  createdAt: string;
}

function displayValue(row: AssayRow): string {
  if (row.canonicalValue != null) return formatAssayValue(row.canonicalValue, row.censoring);
  if (row.valueNumeric != null) return formatAssayValue(row.valueNumeric, row.censoring);
  if (row.valueText != null) return row.valueText;
  return '--';
}

function shownUnit(row: AssayRow): string | null {
  return row.canonicalValue != null ? row.canonicalUnit : row.unit;
}

function displayUnit(row: AssayRow): string {
  return shownUnit(row) ?? '--';
}

function hasReportedProvenance(row: AssayRow): boolean {
  return row.canonicalValue != null && row.valueNumeric != null && row.canonicalUnit !== row.unit;
}

function reportedProvenance(row: AssayRow): string {
  if (!hasReportedProvenance(row)) return '--';
  return `${formatAssayValue(row.valueNumeric, row.censoring)} ${row.unit ?? ''}`.trim();
}

function compareRows(a: AssayRow, b: AssayRow, key: SortKey): number {
  switch (key) {
    case 'sample':
      return a.sampleCode.localeCompare(b.sampleCode);
    case 'analyte':
      return a.analyte.localeCompare(b.analyte);
    case 'quality':
      return a.quality.localeCompare(b.quality);
    case 'created':
      return a.createdAt.localeCompare(b.createdAt);
    case 'time':
      return (
        (a.sampleTime ?? Number.POSITIVE_INFINITY) - (b.sampleTime ?? Number.POSITIVE_INFINITY)
      );
    case 'value':
      return (
        (a.canonicalValue ?? a.valueNumeric ?? Number.POSITIVE_INFINITY) -
        (b.canonicalValue ?? b.valueNumeric ?? Number.POSITIVE_INFINITY)
      );
    default:
      return 0;
  }
}

export function AssaysTab({ runId, onAssaysChanged }: AssaysTabProps) {
  const { scopeKey, principal } = useCurrentUser();
  const canEnter = permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician');
  const queryClient = useQueryClient();
  const [sortKey, setSortKey] = useState<SortKey>('time');
  const [sortDir, setSortDir] = useState<SortDir>('asc');
  const [tablePage, setTablePage] = useState(1);
  const [entryOpen, setEntryOpen] = useState(false);
  const entryFormId = useId();
  const containerRef = useRef<HTMLDivElement>(null);
  const narrow = useNarrowContainer(containerRef, NARROW_CONTAINER_WIDTH);

  // staleTime 0 keeps the read-on-open the tab always had: curation changes these rows
  // without invalidating these keys.
  const samplesQuery = useQuery({
    queryKey: runKeys.samples(scopeKey, runId),
    queryFn: () => samplesAPI.listAllRun(runId),
    staleTime: 0,
  });
  const resultsQuery = useQuery({
    queryKey: runKeys.assayResults(scopeKey, runId),
    queryFn: () => assayResultsAPI.listAllRun(runId),
    staleTime: 0,
  });
  const loading = samplesQuery.isPending || resultsQuery.isPending;
  const loadError = samplesQuery.error ?? resultsQuery.error;
  const error = loadError ? getApiErrorMessage(loadError) : null;
  const samples = samplesQuery.data?.items ?? NO_SAMPLES;
  const results = resultsQuery.data?.items ?? NO_RESULTS;
  const samplesTruncated = samplesQuery.data?.truncated ?? false;
  const resultsTruncated = resultsQuery.data?.truncated ?? false;
  const sampleTotal = samplesQuery.data?.total ?? 0;
  const resultTotal = resultsQuery.data?.total ?? 0;

  const reload = useCallback(
    () =>
      Promise.all(
        [runKeys.samples(scopeKey, runId), runKeys.assayResults(scopeKey, runId)].map((queryKey) =>
          queryClient.invalidateQueries({ queryKey })
        )
      ),
    [queryClient, scopeKey, runId]
  );

  const handleCreated = useCallback(
    async (dataRevision: DataRevision) => {
      await Promise.all([
        reload(),
        queryClient.invalidateQueries({ queryKey: runKeys.assayCount(scopeKey, runId) }),
      ]);
      setTablePage(1);
      onAssaysChanged(dataRevision);
    },
    [reload, queryClient, scopeKey, runId, onAssaysChanged]
  );

  const rows = useMemo<AssayRow[]>(() => {
    const sampleById = new Map(samples.map((sample) => [sample.id, sample]));
    const mapped = results.map<AssayRow>((result) => {
      const sample = sampleById.get(result.sample_id);
      return {
        id: result.id,
        sampleCode: sample?.sample_code ?? '--',
        sampleTime: sample?.sample_time_hours ?? null,
        analyte: result.metric_display_name,
        valueNumeric: result.value_numeric ?? null,
        censoring: result.censoring ?? null,
        valueText: result.value_text ?? null,
        unit: result.unit_symbol ?? null,
        canonicalValue: result.canonical_value_numeric ?? null,
        canonicalUnit: result.canonical_unit_symbol ?? null,
        method: result.method ?? null,
        dilution: result.dilution_factor ?? null,
        quality: result.quality,
        createdAt: result.created_at,
      };
    });
    const sorted = [...mapped].sort((a, b) => compareRows(a, b, sortKey));
    return sortDir === 'asc' ? sorted : sorted.reverse();
  }, [results, samples, sortKey, sortDir]);

  const showReported = useMemo(() => rows.some(hasReportedProvenance), [rows]);
  const tablePageCount = Math.max(1, Math.ceil(rows.length / TABLE_PAGE_SIZE));
  const displayedRows = useMemo(() => {
    const start = (tablePage - 1) * TABLE_PAGE_SIZE;
    return rows.slice(start, start + TABLE_PAGE_SIZE);
  }, [rows, tablePage]);

  useEffect(() => {
    setTablePage((current) => Math.min(current, tablePageCount));
  }, [tablePageCount]);

  function toggleSort(key: SortKey) {
    setTablePage(1);
    if (key === sortKey) {
      setSortDir((dir) => (dir === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortKey(key);
      setSortDir('asc');
    }
  }

  const firstDisplayedResult = (tablePage - 1) * TABLE_PAGE_SIZE + 1;
  const lastDisplayedResult = Math.min(tablePage * TABLE_PAGE_SIZE, rows.length);

  function sortableHeader(key: SortKey, className?: string) {
    const active = key === sortKey;
    const label = SORT_LABELS[key];
    const SortIcon = !active ? IconArrowsSort : sortDir === 'asc' ? IconArrowUp : IconArrowDown;
    return (
      <TableHead
        className={className}
        aria-sort={active ? (sortDir === 'asc' ? 'ascending' : 'descending') : 'none'}
      >
        <button
          type="button"
          onClick={() => toggleSort(key)}
          className="flex items-center gap-1 rounded-sm font-medium outline-none hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50"
          aria-label={`Sort by ${label}`}
        >
          {label}
          <SortIcon
            aria-hidden="true"
            className={cn('size-3', !active && 'text-muted-foreground/50')}
          />
        </button>
      </TableHead>
    );
  }

  const entryReady = !loading && !error && canEnter;
  // With no results the form is the tab's only content; once results exist it opens on demand.
  // Hidden, not unmounted, so a half-typed entry survives closing the form.
  const entryCollapsible = entryReady && rows.length > 0;

  return (
    <div ref={containerRef} className="space-y-4">
      {entryCollapsible && (
        <div className="flex justify-end">
          <Button
            type="button"
            variant={entryOpen ? 'secondary' : 'outline'}
            size="sm"
            aria-expanded={entryOpen}
            aria-controls={entryFormId}
            onClick={() => setEntryOpen((open) => !open)}
          >
            <IconPlus aria-hidden="true" />
            Add assay result
          </Button>
        </div>
      )}
      {entryReady && (
        <div id={entryFormId} hidden={entryCollapsible && !entryOpen}>
          <AssayEntryForm runId={runId} existingSamples={samples} onCreated={handleCreated} />
        </div>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Assay results</CardTitle>
        </CardHeader>
        <CardContent>
          {!loading && !error && (samplesTruncated || resultsTruncated) && (
            <Alert variant="warning" className="mb-3 px-3 py-2">
              <AlertDescription className="block">
                Assay data is incomplete.
                {resultsTruncated && ` Loaded ${results.length} of ${resultTotal} results.`}
                {samplesTruncated && ` Loaded ${samples.length} of ${sampleTotal} samples.`} The
                remaining records are not shown.
              </AlertDescription>
            </Alert>
          )}
          {loading ? (
            <Skeleton className="h-40 w-full" />
          ) : error ? (
            <div className="flex flex-col items-center justify-center py-8 text-center">
              <p className="text-destructive mb-4">{error}</p>
              <Button variant="outline" onClick={() => void reload()}>
                Retry
              </Button>
            </div>
          ) : rows.length === 0 ? (
            <div className="py-10 text-center text-sm text-muted-foreground">
              No assay results recorded for this run.
            </div>
          ) : (
            <div className="space-y-3">
              {narrow ? (
                <>
                  <div className="flex items-center gap-2 text-sm">
                    <Select
                      value={sortKey}
                      onValueChange={(key) => {
                        setTablePage(1);
                        setSortKey(key as SortKey);
                      }}
                    >
                      <SelectTrigger size="sm" aria-label="Sort results by">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {(Object.keys(SORT_LABELS) as SortKey[]).map((key) => (
                          <SelectItem key={key} value={key}>
                            {SORT_LABELS[key]}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => toggleSort(sortKey)}
                      aria-label={sortDir === 'asc' ? 'Ascending' : 'Descending'}
                      title="Reverse sort order"
                    >
                      {sortDir === 'asc' ? (
                        <IconArrowUp aria-hidden="true" />
                      ) : (
                        <IconArrowDown aria-hidden="true" />
                      )}
                    </Button>
                  </div>
                  <ul aria-label="Assay results" className="divide-y border-y">
                    {displayedRows.map((row) => (
                      <AssayResultItem key={row.id} row={row} />
                    ))}
                  </ul>
                </>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      {sortableHeader('sample')}
                      {sortableHeader('time')}
                      {sortableHeader('analyte')}
                      {sortableHeader('value')}
                      <TableHead>Unit</TableHead>
                      {showReported && <TableHead className={SECONDARY_COLUMN}>Reported</TableHead>}
                      <TableHead className={SECONDARY_COLUMN}>Method</TableHead>
                      <TableHead className={SECONDARY_COLUMN}>Dilution</TableHead>
                      {sortableHeader('quality')}
                      {sortableHeader('created', SECONDARY_COLUMN)}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {displayedRows.map((row) => (
                      <TableRow key={row.id}>
                        <TableCell className="font-medium">{row.sampleCode}</TableCell>
                        <TableCell>{row.sampleTime ?? '--'}</TableCell>
                        <TableCell>{row.analyte}</TableCell>
                        <TableCell>{displayValue(row)}</TableCell>
                        <TableCell>{displayUnit(row)}</TableCell>
                        {showReported && (
                          <TableCell className={SECONDARY_COLUMN}>
                            {reportedProvenance(row)}
                          </TableCell>
                        )}
                        <TableCell className={SECONDARY_COLUMN}>{row.method ?? '--'}</TableCell>
                        <TableCell className={SECONDARY_COLUMN}>{row.dilution ?? '--'}</TableCell>
                        <TableCell>
                          <QualityBadge quality={row.quality} />
                        </TableCell>
                        <TableCell className={SECONDARY_COLUMN}>
                          {formatTimestamp(row.createdAt)}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}

              <div className="flex flex-col gap-2 text-sm text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
                <p aria-live="polite">
                  Showing {firstDisplayedResult}&ndash;{lastDisplayedResult} of {rows.length} loaded
                  results ({resultTotal} total)
                </p>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => setTablePage((page) => Math.max(1, page - 1))}
                    disabled={tablePage === 1}
                  >
                    Previous
                  </Button>
                  <span>
                    Page {tablePage} of {tablePageCount}
                  </span>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => setTablePage((page) => Math.min(tablePageCount, page + 1))}
                    disabled={tablePage === tablePageCount}
                  >
                    Next
                  </Button>
                </div>
              </div>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

// The phone row: analyte, value and unit lead; the sample, its time and the quality flag sit
// beneath; everything the table puts in its secondary columns is one tap away.
function AssayResultItem({ row }: { row: AssayRow }) {
  const unit = shownUnit(row);
  const [open, setOpen] = useState(false);
  return (
    <li className="py-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3">
        <span className="min-w-0 font-medium break-words">{row.analyte}</span>
        <span className="ml-auto min-w-0 text-right break-words tabular-nums">
          <span className="font-medium">{displayValue(row)}</span>
          {unit && <span className="text-muted-foreground"> {unit}</span>}
        </span>
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
        <span>{row.sampleCode}</span>
        {row.sampleTime != null && <span>{row.sampleTime} h</span>}
        <QualityBadge quality={row.quality} />
      </div>
      <Collapsible open={open} onOpenChange={setOpen}>
        <CollapsibleTrigger
          className="mt-1 -ml-1 inline-flex min-h-8 items-center gap-1 rounded-sm px-1 text-xs text-muted-foreground outline-none hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50"
          aria-label={`Details for ${row.analyte}, sample ${row.sampleCode}`}
        >
          <IconChevronRight
            aria-hidden="true"
            className={cn('size-3.5 transition-transform', open && 'rotate-90')}
          />
          Details
        </CollapsibleTrigger>
        <CollapsibleContent>
          <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-xs">
            {hasReportedProvenance(row) && (
              <>
                <dt className="text-muted-foreground">Reported</dt>
                <dd>{reportedProvenance(row)}</dd>
              </>
            )}
            <dt className="text-muted-foreground">Method</dt>
            <dd className="break-words">{row.method ?? '--'}</dd>
            <dt className="text-muted-foreground">Dilution</dt>
            <dd>{row.dilution ?? '--'}</dd>
            <dt className="text-muted-foreground">Created</dt>
            <dd>{formatTimestamp(row.createdAt)}</dd>
          </dl>
        </CollapsibleContent>
      </Collapsible>
    </li>
  );
}
