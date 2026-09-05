'use client';

import { IconArrowDown, IconArrowUp } from '@tabler/icons-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { QualityBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import {
  type AssayResultRead,
  assayResultsAPI,
  type SampleRead,
  samplesAPI,
} from '@/lib/api/endpoints/samples';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import { formatMeasurementValue } from '@/lib/format-measurement';
import type { Quality } from '@/lib/validation/common.schema';
import type { DataRevision } from '@/lib/validation/common.schema';
import { AssayEntryForm } from './assay-entry-form';

const TABLE_PAGE_SIZE = 100;

// Applied to the heads and every body cell: hiding the heads alone would put every header
// label from Method rightwards over a column it does not name.
const SECONDARY_COLUMN = 'hidden md:table-cell';

interface AssaysTabProps {
  runId: string;
  onAssaysChanged: (dataRevision: DataRevision) => void;
}

type SortKey = 'sample' | 'time' | 'analyte' | 'value' | 'quality' | 'created';
type SortDir = 'asc' | 'desc';

interface AssayRow {
  id: string;
  sampleCode: string;
  sampleTime: number | null;
  analyte: string;
  valueNumeric: number | null;
  valueText: string | null;
  unit: string | null;
  canonicalValue: number | null;
  canonicalUnit: string | null;
  method: string | null;
  dilution: number | null;
  quality: Quality;
  createdAt: string;
}

function formatTimestamp(value: string | null | undefined): string {
  if (!value) return '--';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '--' : date.toLocaleString();
}

function displayValue(row: AssayRow): string {
  if (row.canonicalValue != null) return formatMeasurementValue(row.canonicalValue);
  if (row.valueNumeric != null) return formatMeasurementValue(row.valueNumeric);
  if (row.valueText != null) return row.valueText;
  return '--';
}

function displayUnit(row: AssayRow): string {
  return (row.canonicalValue != null ? row.canonicalUnit : row.unit) ?? '--';
}

function hasReportedProvenance(row: AssayRow): boolean {
  return (
    row.canonicalValue != null && row.valueNumeric != null && row.canonicalUnit !== row.unit
  );
}

function reportedProvenance(row: AssayRow): string {
  if (!hasReportedProvenance(row)) return '--';
  return `${formatMeasurementValue(row.valueNumeric)} ${row.unit ?? ''}`.trim();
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
  const [samples, setSamples] = useState<SampleRead[]>([]);
  const [results, setResults] = useState<AssayResultRead[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [sortKey, setSortKey] = useState<SortKey>('time');
  const [sortDir, setSortDir] = useState<SortDir>('asc');
  const [tablePage, setTablePage] = useState(1);
  const [sampleTotal, setSampleTotal] = useState(0);
  const [resultTotal, setResultTotal] = useState(0);
  const [samplesTruncated, setSamplesTruncated] = useState(false);
  const [resultsTruncated, setResultsTruncated] = useState(false);
  const loadGeneration = useRef(0);
  const currentRunId = useRef(runId);
  currentRunId.current = runId;

  const load = useCallback(async () => {
    const requestedRunId = runId;
    const generation = ++loadGeneration.current;
    try {
      setLoading(true);
      setError(null);
      const [sampleResponse, resultResponse] = await Promise.all([
        samplesAPI.listAllRun(runId),
        assayResultsAPI.listAllRun(runId),
      ]);
      if (generation !== loadGeneration.current || requestedRunId !== currentRunId.current) {
        return false;
      }

      setSamples(sampleResponse.items);
      setResults(resultResponse.items);
      setSampleTotal(sampleResponse.total);
      setResultTotal(resultResponse.total);
      setSamplesTruncated(sampleResponse.truncated);
      setResultsTruncated(resultResponse.truncated);
      setTablePage(1);
      return true;
    } catch (err) {
      if (generation !== loadGeneration.current || requestedRunId !== currentRunId.current) {
        return false;
      }
      logError(err, { runId, operation: 'loadAssays' });
      setError(getApiErrorMessage(err));
      return true;
    } finally {
      if (generation === loadGeneration.current && requestedRunId === currentRunId.current) {
        setLoading(false);
      }
    }
  }, [runId]);

  useEffect(() => {
    void load();
    return () => {
      loadGeneration.current += 1;
    };
  }, [load]);

  const handleCreated = useCallback(async (dataRevision: DataRevision) => {
    if (await load()) onAssaysChanged(dataRevision);
  }, [load, onAssaysChanged]);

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

  function sortableHeader(key: SortKey, label: string, className?: string) {
    const active = key === sortKey;
    return (
      <TableHead className={className}>
        <button
          type="button"
          onClick={() => toggleSort(key)}
          className="flex items-center gap-1 font-medium hover:text-foreground"
          aria-label={`Sort by ${label}`}
        >
          {label}
          {active &&
            (sortDir === 'asc' ? (
              <IconArrowUp className="size-3" />
            ) : (
              <IconArrowDown className="size-3" />
            ))}
        </button>
      </TableHead>
    );
  }

  return (
    <div className="space-y-4">
      {!loading && !error && (
        <AssayEntryForm runId={runId} existingSamples={samples} onCreated={handleCreated} />
      )}

      <Card>
        <CardHeader>
          <CardTitle>Assay Results</CardTitle>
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
              <Button variant="outline" onClick={load}>
                Retry
              </Button>
            </div>
          ) : rows.length === 0 ? (
            <div className="py-10 text-center text-sm text-muted-foreground">
              No assay results recorded for this run.
            </div>
          ) : (
            <div className="space-y-3">
              <Table>
                <TableHeader>
                  <TableRow>
                    {sortableHeader('sample', 'Sample')}
                    {sortableHeader('time', 'Time (h)')}
                    {sortableHeader('analyte', 'Analyte')}
                    {sortableHeader('value', 'Value')}
                    <TableHead>Unit</TableHead>
                    {showReported && (
                      <TableHead className={SECONDARY_COLUMN}>Reported</TableHead>
                    )}
                    <TableHead className={SECONDARY_COLUMN}>Method</TableHead>
                    <TableHead className={SECONDARY_COLUMN}>Dilution</TableHead>
                    {sortableHeader('quality', 'Quality')}
                    {sortableHeader('created', 'Created', SECONDARY_COLUMN)}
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
