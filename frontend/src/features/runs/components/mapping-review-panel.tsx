'use client';

import { IconCircleCheck, IconRefresh } from '@tabler/icons-react';
import { useCallback, useEffect, useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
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
import { metricMappingsAPI } from '@/lib/api/endpoints/metric-mappings';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { getApiErrorMessage } from '@/lib/error-utils';
import { formatUnitSymbol } from '@/lib/units';
import type { MetricMapping } from '@/lib/validation/metric-mappings.schema';
import type { MetricListItem } from '@/lib/validation/metrics.schema';

interface MappingReviewPanelProps {
  runId: string;
}

/** Metrics offered in the assignment control. The catalog is a few hundred entries. */
const METRICS_PAGE_LIMIT = 200;

function methodLabel(value: string): string {
  return value.replaceAll('_', ' ');
}

function UnitCell({ mapping }: { mapping: MetricMapping }): React.ReactElement {
  const label = {
    resolved: 'Resolved',
    absent: 'No unit assigned',
    absent_default: 'Metric default',
    explicit_unresolved: 'Unknown unit',
  }[mapping.unit_resolution];
  const unresolved = mapping.unit_resolution === 'explicit_unresolved';
  const unit = formatUnitSymbol(mapping.unit?.symbol);

  return (
    <div className="min-w-36 space-y-1">
      <div className="flex flex-wrap items-center gap-2">
        {unit && <span>{unit}</span>}
        <Badge variant={unresolved ? 'outline' : 'secondary'}>{label}</Badge>
      </div>
      <div className="max-w-56 break-words text-xs text-muted-foreground">
        {mapping.unit_symbol_raw === null ? 'No unit in file' : `File: ${mapping.unit_symbol_raw}`}
      </div>
      {unresolved && (
        <div className="max-w-56 text-xs text-muted-foreground">
          Resolve the unit before reprocessing this source.
        </div>
      )}
    </div>
  );
}

function MetricCell({
  mapping,
  metrics,
  disabled,
  onAssign,
}: {
  mapping: MetricMapping;
  metrics: MetricListItem[];
  disabled: boolean;
  onAssign: (code: string) => void;
}): React.ReactElement {
  return (
    <div className="space-y-1">
      {mapping.current_metric && (
        <div className="text-xs text-muted-foreground">{mapping.current_metric.code}</div>
      )}
      <Select
        value={mapping.current_metric?.code ?? ''}
        onValueChange={onAssign}
        disabled={disabled || metrics.length === 0}
      >
        <SelectTrigger
          className="w-full min-w-[12rem]"
          aria-label={`Metric for ${mapping.original_column}`}
        >
          <SelectValue placeholder="Assign metric…" />
        </SelectTrigger>
        <SelectContent>
          {metrics.map((metric) => (
            <SelectItem key={metric.code} value={metric.code}>
              {metric.display_name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

export function MappingReviewPanel({ runId }: MappingReviewPanelProps) {
  const [mappings, setMappings] = useState<MetricMapping[]>([]);
  const [metrics, setMetrics] = useState<MetricListItem[]>([]);
  const [metricsLoaded, setMetricsLoaded] = useState(false);
  const [loading, setLoading] = useState(true);
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setLoading(true);
      setError(null);
      // The catalog failure is not fatal: the table is still shown without the picker's options.
      const [response, catalog] = await Promise.all([
        metricMappingsAPI.listForRun(runId, { limit: 200 }),
        metricsAPI
          .list({ limit: METRICS_PAGE_LIMIT })
          .then((result) => result.metrics.filter((metric) => metric.is_active))
          .catch(() => null),
      ]);
      setMappings(response.mappings);
      if (catalog) {
        setMetrics(
          [...catalog].sort((left, right) => left.display_name.localeCompare(right.display_name))
        );
        setMetricsLoaded(true);
      }
    } catch (err) {
      setError(getApiErrorMessage(err));
    } finally {
      setLoading(false);
    }
  }, [runId]);

  useEffect(() => {
    load();
  }, [load]);

  // The row is replaced from the response, not refetched: a reload would blank every other
  // row's picker while it ran.
  const applyToRow = useCallback(
    async (mapping: MetricMapping, write: () => Promise<MetricMapping>, done: string) => {
      try {
        setPendingId(mapping.id);
        setError(null);
        setMessage(null);
        const updated = await write();
        setMappings((current) => current.map((row) => (row.id === updated.id ? updated : row)));
        setMessage(done);
      } catch (err) {
        setError(getApiErrorMessage(err));
      } finally {
        setPendingId(null);
      }
    },
    []
  );

  const emptyCatalog = metricsLoaded && metrics.length === 0;

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-3">
        <CardTitle>Metric Mappings</CardTitle>
        <Button variant="outline" size="sm" onClick={load} disabled={loading}>
          <IconRefresh className="mr-2 size-4" />
          Refresh
        </Button>
      </CardHeader>
      <CardContent className="space-y-3">
        <p className="text-sm text-muted-foreground">
          Mapping edits do not change existing data or plots. Confirm the mapping, then reprocess its source to apply the changes.
        </p>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        {message && <p role="status" className="text-sm text-muted-foreground">{message}</p>}
        {emptyCatalog && (
          <Alert variant="warning" className="px-3 py-2">
            <AlertDescription className="block">
              The metric catalog is empty — an administrator must seed it before columns can be
              mapped.
            </AlertDescription>
          </Alert>
        )}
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
                    <MetricCell
                      mapping={mapping}
                      metrics={metrics}
                      disabled={pendingId !== null}
                      onAssign={(code) =>
                        void applyToRow(
                          mapping,
                          () =>
                            metricMappingsAPI.update(mapping.id, { measurement_type_code: code }),
                          `${mapping.original_column} mapped to ${code}. Confirm it, then reprocess the source to update existing data and plots.`
                        )
                      }
                    />
                  </TableCell>
                  <TableCell>
                    <UnitCell mapping={mapping} />
                  </TableCell>
                  <TableCell>{methodLabel(mapping.resolution_method)}</TableCell>
                  <TableCell>{Math.round(mapping.confidence)}%</TableCell>
                  <TableCell>{mapping.source_data_context.raw_count}</TableCell>
                  <TableCell className="text-right">
                    {mapping.current_metric === null ? (
                      <Badge variant="outline">Needs mapping</Badge>
                    ) : mapping.is_confirmed ? (
                      <Badge variant="secondary">
                        <IconCircleCheck className="size-3" />
                        Confirmed
                      </Badge>
                    ) : (
                      <Button
                        size="sm"
                        // The confirm route, not PATCH's `confirm` flag: it records a REVIEW in the audit log.
                        onClick={() =>
                          void applyToRow(
                            mapping,
                            () => metricMappingsAPI.confirm(mapping.id),
                            `${mapping.original_column} confirmed. Reprocess the source to update existing data and plots.`
                          )
                        }
                        disabled={pendingId !== null}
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
