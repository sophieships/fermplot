'use client';

import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { TablePagination } from '@/components/table-pagination';
import { QualityBadge } from '@/components/ui/badge';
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
import { curationAPI } from '@/lib/api/endpoints/curation';
import { formatElapsedHours, formatMeasurement, NO_VALUE } from '@/lib/format-measurement';
import { humanizeCode } from '@/lib/status';
import { formatUnitSymbol } from '@/lib/units';
import type { DataRevision } from '@/lib/validation/common.schema';
import { type PointAddress, pointAddressKey } from '@/lib/validation/curation.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { runKeys } from '../lib/query-keys';

const PAGE_SIZE = 50;

export function FlaggedPointsPanel({
  runId,
  dataRevision,
  cell,
}: {
  runId: string;
  dataRevision: DataRevision;
  cell?: PointAddress;
}) {
  const { scopeKey } = useCurrentUser();
  const [offset, setOffset] = useState(0);
  const { data, error, isPending, refetch } = useQuery({
    queryKey: runKeys.flaggedPoints(scopeKey, runId, dataRevision, offset, cell),
    queryFn: ({ signal }) =>
      curationAPI.listFlaggedPoints(runId, { limit: PAGE_SIZE, offset, ...cell }, signal),
  });

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2 id="flagged-points-title">{cell ? 'Flagged point' : 'Flagged points'}</h2>
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        {isPending && <Skeleton className="h-24 w-full" />}
        {error && <LoadError error={error} onRetry={() => void refetch()} />}
        {data?.points.length === 0 && (
          <p className="text-sm text-muted-foreground">
            {offset === 0 ? 'No flagged points' : 'No flagged points on this page'}
          </p>
        )}
        {data && data.points.length > 0 && (
          <Table aria-labelledby="flagged-points-title" className="table-fixed sm:table-auto">
            <TableHeader>
              <TableRow>
                <TableHead>Metric</TableHead>
                <TableHead className="w-14 sm:w-auto">Time</TableHead>
                <TableHead className="w-20 sm:w-auto">Value</TableHead>
                <TableHead className="whitespace-normal">Rule or action</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.points.map((point) => (
                <TableRow key={pointAddressKey(point)}>
                  <TableCell className="font-medium whitespace-normal">
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                      {cell ? (
                        point.metric_name
                      ) : (
                        <Link
                          to="/runs/$id"
                          params={{ id: runId }}
                          search={{
                            tab: 'data',
                            metrics: point.metric_code,
                            point: point.time_hours?.toString(),
                            invalidated: point.quality === 'bad' ? '1' : undefined,
                            source: point.data_source_id,
                            column: point.column_name,
                            row: point.row_index.toString(),
                          }}
                          className="inline-flex min-h-6 items-center text-primary underline underline-offset-4"
                        >
                          {point.metric_name}
                        </Link>
                      )}
                      <QualityBadge quality={point.quality} />
                    </div>
                  </TableCell>
                  <TableCell className="tabular-nums whitespace-normal">
                    {formatElapsedHours(point.time_hours)}
                  </TableCell>
                  <TableCell className="tabular-nums whitespace-normal">
                    {formatMeasurement(point.value, formatUnitSymbol(point.unit))}
                  </TableCell>
                  <TableCell className="whitespace-normal">
                    {point.curation
                      ? [humanizeCode(point.curation.action_type), point.curation.reason]
                          .filter(Boolean)
                          .join(' · ')
                      : point.validation_flags
                          .filter((flag) => flag.severity !== 'info')
                          .map((flag) => humanizeCode(flag.rule))
                          .join(', ') || NO_VALUE}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        {data && (
          <TablePagination
            offset={offset}
            limit={PAGE_SIZE}
            total={data.total}
            onOffsetChange={setOffset}
            label="Flagged point pages"
          />
        )}
      </CardContent>
    </Card>
  );
}
