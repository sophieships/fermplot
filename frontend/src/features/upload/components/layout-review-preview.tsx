import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { formatElapsedHours } from '@/lib/format-measurement';
import { formatCount } from '@/lib/format-number';
import { formatTimestamp, formatTimestampIn } from '@/lib/format-timestamp';
import { humanizeCode } from '@/lib/status';
import type {
  PreviewSeries,
  SourceFilePreview,
  SourceFileRefusal,
} from '@/lib/validation/source-files.schema';

type Fact = [string, SourceFileRefusal['context'][string] | undefined];

function shown(value: Fact[1]): string {
  if (typeof value === 'number') return formatCount(value);
  return typeof value === 'string' ? value : JSON.stringify(value);
}

/** A refusal with the cell it names, or the bound it is over. */
export function LayoutRefusalAlert({
  title,
  refusal,
}: {
  title: string;
  refusal: SourceFileRefusal;
}) {
  const { row, column, value, bound, limit, found } = refusal.context;
  const overBound = bound !== undefined && limit !== undefined;
  const facts: Fact[] = overBound
    ? [
        ['Bound', bound],
        ['Limit', limit],
        ['Found', found],
      ]
    : [
        ['Row', row],
        ['Column', column],
        ['Cell', value],
      ];
  return (
    <Alert variant="error">
      <AlertTitle>{overBound ? 'Too large to preview' : title}</AlertTitle>
      <AlertDescription className="block space-y-2">
        <p>{refusal.message}</p>
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 text-xs">
          {facts
            .filter(([, fact]) => fact !== undefined && fact !== null)
            .map(([name, fact]) => (
              <div key={name} className="contents">
                <dt className="font-medium">{name}</dt>
                <dd className="font-mono">{shown(fact)}</dd>
              </div>
            ))}
        </dl>
      </AlertDescription>
    </Alert>
  );
}

function Reading({
  reading,
  unit,
  zone,
}: {
  reading: PreviewSeries['first'];
  unit: string | null;
  zone: string;
}) {
  const { ts_utc: instant } = reading;
  return (
    <>
      <span className="font-mono">
        {reading.value_raw}
        {unit && ` ${unit}`}
      </span>
      <span className="text-muted-foreground block text-xs">
        {instant === null
          ? formatElapsedHours(reading.time_hours)
          : zone
            ? formatTimestampIn(instant, zone)
            : formatTimestamp(instant)}
      </span>
    </>
  );
}

export function LayoutReviewPreview({
  preview,
  zone,
  stale,
}: {
  preview: SourceFilePreview;
  zone: string;
  stale: boolean;
}) {
  if (preview.refusal) {
    return <LayoutRefusalAlert title="Refused under these answers" refusal={preview.refusal} />;
  }
  const { accounting } = preview;
  return (
    <section aria-label="Readings" aria-busy={stale} className={stale ? 'opacity-50' : undefined}>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Channel</TableHead>
            <TableHead>Readings</TableHead>
            <TableHead>First</TableHead>
            <TableHead>Last</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {preview.series.map((series) => (
            <TableRow key={series.channel}>
              <TableCell className="whitespace-normal">
                {series.channel}
                <span className="text-muted-foreground block text-xs">
                  {series.binding?.metric?.name ?? 'No metric'}
                </span>
                {series.withheld && (
                  <span className="text-warning block text-xs">
                    Withheld: {humanizeCode(series.withheld)}
                  </span>
                )}
              </TableCell>
              <TableCell>{formatCount(series.record_count)}</TableCell>
              <TableCell>
                <Reading reading={series.first} unit={series.unit_symbol} zone={zone} />
              </TableCell>
              <TableCell>
                <Reading reading={series.last} unit={series.unit_symbol} zone={zone} />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {accounting && (
        <p className="text-muted-foreground mt-2 text-xs">
          {formatCount(accounting.rows_read)} rows read, {formatCount(accounting.rows_excluded)}{' '}
          excluded, {formatCount(accounting.blank_rows)} blank
        </p>
      )}
    </section>
  );
}
