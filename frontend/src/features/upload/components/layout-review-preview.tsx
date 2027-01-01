import type { ReactNode } from 'react';
import { ClockReviewNote } from '@/components/clock-review-note';
import { ExcelTimeNote } from '@/components/excel-time-note';
import { ImportOmissions, type LoadOmissions } from '@/components/import-omissions';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import type {
  PreviewSeries,
  SourceFilePreview,
  SourceFileRefusal,
} from '@/lib/api/endpoints/source-files';
import { formatElapsedHours } from '@/lib/format-measurement';
import { formatCount } from '@/lib/format-number';
import { formatTimestamp, formatTimestampIn } from '@/lib/format-timestamp';
import { importMessage } from '@/lib/import-message';
import { humanizeCode } from '@/lib/status';
import { metricQuestion } from '../lib/channel-choices';

type Context = SourceFileRefusal['context'];
type Fact = [string, Context[string] | undefined];

function shown(value: Fact[1]): string {
  if (typeof value === 'number') return formatCount(value);
  return typeof value === 'string' ? value : JSON.stringify(value);
}

function overBound(context: Context): boolean {
  return context.bound !== undefined && context.limit !== undefined;
}

function refusalFacts(context: Context): Fact[] {
  if (overBound(context)) {
    return [
      ['Limit on', typeof context.bound === 'string' ? humanizeCode(context.bound) : context.bound],
      ['Limit', context.limit],
      ['Found', context.found],
    ];
  }
  if (context.header_row !== undefined) {
    return [
      ['Row', context.header_row],
      ['Last row', context.rows],
    ];
  }
  return [
    ['Row', context.row],
    ['Column', context.column],
    ['Cell', context.value],
    ['Rule unit', context.reason === 'gas_unit_not_molar_flow' ? context.declared_unit : undefined],
  ];
}

/** A refusal with the cell or header row it names, or the bound it is over. */
export function LayoutRefusalAlert({
  title,
  refusal,
}: {
  title: string;
  refusal: SourceFileRefusal;
}) {
  const facts = refusalFacts(refusal.context);
  const { reason, action } = importMessage(refusal.code, refusal.message);
  return (
    <Alert variant="error">
      <AlertTitle>{overBound(refusal.context) ? 'Too large to preview' : title}</AlertTitle>
      <AlertDescription layout="stack">
        <p>{reason}</p>
        <p>{action}</p>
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
        {unit === '%' && reading.value !== null ? reading.value : reading.value_raw}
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

function Selection({
  accounting,
  load,
}: {
  accounting: NonNullable<SourceFilePreview['accounting']>;
  load?: LoadOmissions;
}) {
  const { sheet, preamble_sample, selected_sample } = accounting;
  return (
    <div className="mb-3 space-y-1 text-sm">
      {sheet && <h4 className="font-medium">Sheet {sheet}</h4>}
      <ClockReviewNote review={accounting.clock_review} />
      <ExcelTimeNote rows={accounting.excel_time_rows} />
      {accounting.source_marks?.map(({ column, count, reason, rows }) => (
        <div key={`${column}-${reason}`} className="text-sm">
          Column {accounting.first_column + column + 1} · {count} kept and flagged as questionable ·
          rows {rows.join(', ')}
          {count > rows.length ? '…' : ''}
        </div>
      ))}
      {accounting.missing_channels?.length ? (
        <p className="text-warning">
          No readings kept for {accounting.missing_channels.join(', ')}
        </p>
      ) : null}
      <ImportOmissions groups={accounting.omissions} load={load} />
      {[
        { label: 'Preamble', cells: preamble_sample },
        { label: 'Selected readings', cells: selected_sample },
      ].map(
        ({ label, cells }) =>
          cells.length > 0 && (
            <div key={label} className="flex flex-wrap gap-x-3 gap-y-1">
              <span className="text-muted-foreground">{label}</span>
              {cells.map(({ row, column, text }) => (
                <span
                  key={`${row}:${column}`}
                  className="font-mono text-xs whitespace-pre-wrap break-all"
                >
                  R{row}C{column + 1} {text}
                </span>
              ))}
            </div>
          )
      )}
    </div>
  );
}

const EVERY_SERIES = () => true;

export function LayoutReviewPreview({
  preview,
  loadOmissions,
  zone,
  stale,
  rule,
  shows = EVERY_SERIES,
  preambleOnly,
}: {
  preview: SourceFilePreview;
  loadOmissions?: LoadOmissions;
  zone: string;
  stale: boolean;
  rule?: (series: PreviewSeries) => ReactNode;
  shows?: (series: PreviewSeries) => boolean;
  preambleOnly?: boolean;
}) {
  const { refusal, accounting } = preview;
  const refused = refusal && (
    <LayoutRefusalAlert title="Refused under these answers" refusal={refusal} />
  );
  if (refused && preview.series.length === 0) return refused;
  if (preambleOnly)
    return (
      accounting && (
        <Selection
          key={preview.preview_digest}
          load={loadOmissions}
          accounting={{ ...accounting, selected_sample: [] }}
        />
      )
    );
  return (
    <>
      {refused}
      <section aria-label="Readings" aria-busy={stale} className={stale ? 'opacity-50' : undefined}>
        {accounting && (
          <Selection key={preview.preview_digest} load={loadOmissions} accounting={accounting} />
        )}
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Channel</TableHead>
              {rule && <TableHead>Rule</TableHead>}
              <TableHead>Readings</TableHead>
              <TableHead>First</TableHead>
              <TableHead>Last</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {preview.series.filter(shows).map((series) => (
              <TableRow key={series.channel}>
                <TableCell className="whitespace-normal">
                  {!series.binding?.metric && series.binding?.candidates?.length ? (
                    metricQuestion(series.channel, series.binding.candidates, series.unit_symbol)
                  ) : (
                    <>
                      {series.channel}
                      <span className="text-muted-foreground block text-xs">
                        {series.ignore_reason
                          ? `Ignored: ${humanizeCode(series.ignore_reason)}`
                          : (series.binding?.metric?.name ?? 'No metric')}
                      </span>
                    </>
                  )}
                  {/\s[x×]\s*\d+(?:[.,]\d+)?$/i.test(series.channel) && (
                    <span className="block text-warning">
                      Scale in header. Values shown as recorded.
                    </span>
                  )}
                  {series.withheld && (
                    <span className="text-warning block text-xs">
                      Excluded from calculations · {humanizeCode(series.withheld)}
                    </span>
                  )}
                </TableCell>
                {rule && <TableCell className="align-top">{rule(series)}</TableCell>}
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
            excluded, {formatCount(accounting.rows_unread)} unread,{' '}
            {formatCount(accounting.blank_rows)} blank
            {!!accounting.rows_lost && `, ${formatCount(accounting.rows_lost)} left out`}
            {accounting.rows_outside_block != null &&
              `, ${formatCount(accounting.rows_outside_block)} outside the selected block`}
          </p>
        )}
      </section>
    </>
  );
}
