import { Link } from '@tanstack/react-router';
import { ExcelTimeNote } from '@/components/excel-time-note';
import { IngestionStatus } from '@/components/ingestion-status';
import { LoadError } from '@/components/load-error';
import { StatusUnavailable } from '@/components/status-unavailable';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { countLabel } from '@/lib/count-label';
import { importText } from '@/lib/import-message';
import type { LayoutSplit } from '../hooks/use-layout-split';

/** Each series' run and outcome, and the failures grouped by reason, as the split's jobs end. */
export function SplitOutcome({ outcome }: { outcome: LayoutSplit['outcome'] }) {
  if (!outcome.data) {
    return outcome.isError ? (
      <LoadError error={outcome.error} onRetry={() => void outcome.refetch()} />
    ) : (
      <Skeleton className="h-40 w-full" />
    );
  }
  const unavailable = outcome.isError && (
    <StatusUnavailable
      error={outcome.error}
      retry={() => void outcome.refetch()}
      fetching={outcome.isFetching}
    />
  );
  const { series, failures, active, filename, excel_time_rows } = outcome.data;
  return (
    <div className="space-y-4">
      {unavailable}
      {active === 0 && <ExcelTimeNote rows={excel_time_rows} filename={filename ?? undefined} />}
      {active > 0 && (
        <p role="status" className="text-muted-foreground text-sm">
          {active} of {series.length} series still ingesting…
        </p>
      )}
      {failures.length > 0 && (
        <section aria-labelledby="split-failures-heading" className="space-y-2">
          <h4 id="split-failures-heading" className="text-sm font-medium">
            Failed series
          </h4>
          <ul className="space-y-2">
            {failures.map((group) => (
              <li key={group.code}>
                <p className="text-sm tabular-nums">
                  {`${importText(group.code)} · ${group.count}`}
                </p>
                <p className="text-muted-foreground font-mono text-xs [overflow-wrap:anywhere]">
                  {group.series.join(', ')}
                </p>
              </li>
            ))}
          </ul>
        </section>
      )}
      <Table aria-label="Series outcomes" containerClassName="max-h-[36rem] overflow-y-auto">
        <TableHeader>
          <TableRow>
            <TableHead>Series</TableHead>
            <TableHead>Run</TableHead>
            <TableHead>Outcome</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {series.map((one) => (
            <TableRow key={one.position}>
              <TableCell className="font-mono">{one.series}</TableCell>
              <TableCell>
                <Link
                  to="/runs/$id"
                  params={{ id: one.run.id }}
                  className="text-primary underline underline-offset-4 [overflow-wrap:anywhere]"
                >
                  {one.run.name}
                </Link>
              </TableCell>
              <TableCell className="space-y-1">
                {one.omitted_readings ? (
                  <span className="text-warning">
                    {countLabel(one.omitted_readings, 'reading')} left out
                  </span>
                ) : (
                  <IngestionStatus status={one.status} />
                )}
                {one.failure && (
                  <p className="text-muted-foreground text-xs [overflow-wrap:anywhere]">
                    {one.failure.message}
                  </p>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
