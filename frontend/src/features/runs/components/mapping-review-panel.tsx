'use client';

import { CheckCircle2, RefreshCw } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { Badge } from '@/components/ui/badge';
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
import { metricMappingsAPI } from '@/lib/api/endpoints/metric-mappings';
import type { MetricMapping } from '@/lib/validation/metric-mappings.schema';

interface MappingReviewPanelProps {
  runId: string;
}

function methodLabel(value: string): string {
  return value.replaceAll('_', ' ');
}

function unitLabel(mapping: MetricMapping): string {
  if (mapping.unit?.symbol) return mapping.unit.symbol;
  const rawUnits = mapping.source_data_context.unit_raw_values;
  return rawUnits.length > 0 ? rawUnits.join(', ') : '--';
}

export function MappingReviewPanel({ runId }: MappingReviewPanelProps) {
  const [mappings, setMappings] = useState<MetricMapping[]>([]);
  const [loading, setLoading] = useState(true);
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setLoading(true);
      setError(null);
      const response = await metricMappingsAPI.listForRun(runId, { limit: 200 });
      setMappings(response.mappings);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load metric mappings');
    } finally {
      setLoading(false);
    }
  }, [runId]);

  useEffect(() => {
    load();
  }, [load]);

  async function confirmMapping(mappingId: string) {
    try {
      setConfirmingId(mappingId);
      setError(null);
      await metricMappingsAPI.confirm(mappingId);
      setMessage('Mapping confirmed.');
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to confirm mapping');
    } finally {
      setConfirmingId(null);
    }
  }

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-3">
        <CardTitle>Metric Mappings</CardTitle>
        <Button variant="outline" size="sm" onClick={load} disabled={loading}>
          <RefreshCw className="mr-2 size-4" />
          Refresh
        </Button>
      </CardHeader>
      <CardContent className="space-y-3">
        {error && <p className="text-sm text-destructive">{error}</p>}
        {message && <p className="text-sm text-muted-foreground">{message}</p>}
        {loading ? (
          <Skeleton className="h-56 w-full" />
        ) : mappings.length === 0 ? (
          <div className="py-12 text-center text-sm text-muted-foreground">
            No metric mappings recorded for this run.
          </div>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Column</TableHead>
                <TableHead>Metric</TableHead>
                <TableHead>Unit</TableHead>
                <TableHead>Method</TableHead>
                <TableHead>Confidence</TableHead>
                <TableHead>Rows</TableHead>
                <TableHead className="text-right">State</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {mappings.map((mapping) => (
                <TableRow key={mapping.id}>
                  <TableCell className="font-medium">{mapping.original_column}</TableCell>
                  <TableCell>
                    {mapping.current_metric ? (
                      <>
                        <div className="font-medium">{mapping.current_metric.display_name}</div>
                        <div className="text-xs text-muted-foreground">
                          {mapping.current_metric.code}
                        </div>
                      </>
                    ) : (
                      <span className="text-sm text-muted-foreground">Unresolved</span>
                    )}
                  </TableCell>
                  <TableCell>{unitLabel(mapping)}</TableCell>
                  <TableCell>{methodLabel(mapping.resolution_method)}</TableCell>
                  <TableCell>{Math.round(mapping.confidence)}%</TableCell>
                  <TableCell>{mapping.source_data_context.raw_count}</TableCell>
                  <TableCell className="text-right">
                    {mapping.current_metric === null ? (
                      <Badge variant="outline">Needs mapping</Badge>
                    ) : mapping.is_confirmed ? (
                      <Badge variant="secondary">
                        <CheckCircle2 className="size-3" />
                        Confirmed
                      </Badge>
                    ) : (
                      <Button
                        size="sm"
                        onClick={() => confirmMapping(mapping.id)}
                        disabled={confirmingId === mapping.id}
                      >
                        Confirm
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}
