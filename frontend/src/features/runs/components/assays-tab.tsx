'use client';

import { ArrowDown, ArrowUp } from 'lucide-react';
import { useCallback, useEffect, useMemo, useState } from 'react';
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
import { AssayEntryForm } from './assay-entry-form';

// Backend caps a single page at 500 rows; request the max so the table and
// chart overlay reflect the full result set rather than the default 100.
const LIST_LIMIT = 500;

interface AssaysTabProps {
  runId: string;
  onAssaysChanged: () => void;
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
  method: string | null;
  dilution: number | null;
  quality: string;
  createdAt: string;
}

function formatTimestamp(value: string | null | undefined): string {
  if (!value) return '--';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '--' : date.toLocaleString();
}

function displayValue(row: AssayRow): string {
  if (row.valueNumeric != null) return String(row.valueNumeric);
  if (row.valueText != null) return row.valueText;
  return '--';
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
        (a.valueNumeric ?? Number.POSITIVE_INFINITY) - (b.valueNumeric ?? Number.POSITIVE_INFINITY)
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

  const load = useCallback(async () => {
    try {
      setLoading(true);
      setError(null);
      const [sampleResponse, resultResponse] = await Promise.all([
        samplesAPI.listRun(runId, { limit: LIST_LIMIT }),
        assayResultsAPI.listRun(runId, { limit: LIST_LIMIT }),
      ]);
      setSamples(sampleResponse.samples);
      setResults(resultResponse.assay_results);
    } catch (err) {
      logError(err, { runId, operation: 'loadAssays' });
      setError(getApiErrorMessage(err));
    } finally {
      setLoading(false);
    }
  }, [runId]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleCreated = useCallback(async () => {
    await load();
    onAssaysChanged();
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
        method: result.method ?? null,
        dilution: result.dilution_factor ?? null,
        quality: result.quality,
        createdAt: result.created_at,
      };
    });
    const sorted = [...mapped].sort((a, b) => compareRows(a, b, sortKey));
    return sortDir === 'asc' ? sorted : sorted.reverse();
  }, [results, samples, sortKey, sortDir]);

  function toggleSort(key: SortKey) {
    if (key === sortKey) {
      setSortDir((dir) => (dir === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortKey(key);
      setSortDir('asc');
    }
  }

  function sortableHeader(key: SortKey, label: string) {
    const active = key === sortKey;
    return (
      <TableHead>
        <button
          type="button"
          onClick={() => toggleSort(key)}
          className="flex items-center gap-1 font-medium hover:text-foreground"
          aria-label={`Sort by ${label}`}
        >
          {label}
          {active &&
            (sortDir === 'asc' ? <ArrowUp className="size-3" /> : <ArrowDown className="size-3" />)}
        </button>
      </TableHead>
    );
  }

  return (
    <div className="space-y-4">
      <AssayEntryForm runId={runId} existingSamples={samples} onCreated={handleCreated} />

      <Card>
        <CardHeader>
          <CardTitle>Assay Results</CardTitle>
        </CardHeader>
        <CardContent>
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
            <Table>
              <TableHeader>
                <TableRow>
                  {sortableHeader('sample', 'Sample')}
                  {sortableHeader('time', 'Time (h)')}
                  {sortableHeader('analyte', 'Analyte')}
                  {sortableHeader('value', 'Value')}
                  <TableHead>Unit</TableHead>
                  <TableHead>Method</TableHead>
                  <TableHead>Dilution</TableHead>
                  {sortableHeader('quality', 'Quality')}
                  {sortableHeader('created', 'Created')}
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => (
                  <TableRow key={row.id}>
                    <TableCell className="font-medium">{row.sampleCode}</TableCell>
                    <TableCell>{row.sampleTime ?? '--'}</TableCell>
                    <TableCell>{row.analyte}</TableCell>
                    <TableCell>{displayValue(row)}</TableCell>
                    <TableCell>{row.unit ?? '--'}</TableCell>
                    <TableCell>{row.method ?? '--'}</TableCell>
                    <TableCell>{row.dilution ?? '--'}</TableCell>
                    <TableCell>{row.quality}</TableCell>
                    <TableCell>{formatTimestamp(row.createdAt)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
