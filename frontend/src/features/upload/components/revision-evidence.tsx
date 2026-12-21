import { useQuery } from '@tanstack/react-query';
import { LoadError } from '@/components/load-error';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Skeleton } from '@/components/ui/skeleton';
import type { SourceProfileRevision } from '@/lib/api/endpoints/source-profiles';
import { isAPIError } from '@/lib/api/errors';
import { useCurrentUser } from '@/providers/auth-provider';
import { inspectionOptions } from '../hooks/use-layout-review';
import { seriesOptions } from '../hooks/use-layout-split';
import { previewOptions } from '../hooks/use-rule-preview';
import { asRecord, questionHeading } from '../lib/layout-answers';
import { splitLayout } from '../lib/layout-split';
import { boundRefusal, CommandError } from './layout-review-approve';
import { LayoutReviewCells } from './layout-review-cells';
import { LayoutRefusalAlert, LayoutReviewPreview } from './layout-review-preview';
import { tableSpan } from './layout-review-table';

export function useRevisionPreview(stagedId: string | null, revision: SourceProfileRevision) {
  const { scopeKey } = useCurrentUser();
  const { layout, channels, example_timezone } = revision;
  const read = useQuery({
    ...previewOptions(scopeKey, stagedId, layout, channels, example_timezone),
    staleTime: 0,
  });
  const preview = read.data?.preview;
  const sheet = asRecord(layout.container)?.sheet;
  const inspection = useQuery({
    ...inspectionOptions(scopeKey, preview ? stagedId : null, {
      sheet: typeof sheet === 'string' ? sheet : null,
      headerRow: preview?.accounting?.header_row ?? null,
    }),
    retry: false,
  });
  const split = splitLayout(layout);
  const vessels = useQuery(seriesOptions(scopeKey, preview ? stagedId : null, split));
  const queries = [read, inspection, ...(split ? [vessels] : [])];
  const failed = queries.find((query) => query.isError);
  const busy = queries.some((query) => query.isFetching || query.isPending);
  const mismatch = [preview, inspection.data, vessels.data].some(
    (data) => data && (data.id !== stagedId || data.sha256 !== preview?.sha256)
  );
  return {
    preview,
    inspection: inspection.data,
    vessels: vessels.data,
    failed,
    busy,
    mismatch,
    refresh: () => read.refetch(),
  };
}

type Evidence = ReturnType<typeof useRevisionPreview>;

function differences(original: Evidence, next: Evidence) {
  const changes: string[] = [];
  const first = original.preview;
  const second = next.preview;
  if (!first || !second) return changes;
  const before = original.inspection?.sample[0]?.cells ?? [];
  const after = next.inspection?.sample[0]?.cells ?? [];
  if (after.length && JSON.stringify(before) !== JSON.stringify(after)) {
    changes.push(`Headers changed · ${after.join(' · ')}`);
  }
  const channels = new Map(second.series.map((series) => [series.channel, series]));
  for (const { channel, unit_symbol, binding } of first.series) {
    const current = channels.get(channel);
    if (!current) {
      if (!second.refusal || (before.includes(channel) && after.length && !after.includes(channel)))
        changes.push(`Missing channel · ${channel}`);
      if (second.refusal && first.accounting?.units_row) {
        const index = after.indexOf(channel);
        const raw = next.inspection?.sample[1]?.cells[index];
        if (raw && raw !== unit_symbol) changes.push(`${channel} · Check unit · ${raw}`);
      }
      continue;
    }
    channels.delete(channel);
    if (current.unit_symbol !== unit_symbol) {
      changes.push(
        `${channel} · ${unit_symbol ?? 'No unit'} → ${current.unit_symbol ?? 'No unit'}`
      );
    }
    if (
      current.withheld ||
      current.binding?.metric?.id !== binding?.metric?.id ||
      current.binding?.unit?.id !== binding?.unit?.id
    )
      changes.push(`Check mapping · ${channel}`);
  }
  for (const channel of channels.keys()) changes.push(`Extra channel · ${channel}`);
  const labels = (file: Evidence) => file.vessels?.series.map(({ label }) => label) ?? [];
  const initial = new Set(labels(original));
  for (const label of labels(next)) {
    if (!initial.delete(label)) changes.push(`Extra vessel · ${label}`);
  }
  if (next.vessels && !next.vessels.refusal)
    for (const label of initial) changes.push(`Missing vessel · ${label}`);
  const sheets = new Set(original.inspection?.sheets.map(({ name }) => name));
  for (const sheet of next.inspection?.sheets ?? []) {
    if (!sheets.has(sheet.name) && sheet.tables.length) changes.push(`Extra sheet · ${sheet.name}`);
  }
  if (second.layout_fingerprint && first.layout_fingerprint !== second.layout_fingerprint)
    changes.push('Table headers or units differ.');
  const initialRows = first.accounting;
  const nextRows = second.accounting;
  if (
    initialRows &&
    nextRows &&
    (initialRows.rows_unread !== nextRows.rows_unread ||
      initialRows.rows_excluded !== nextRows.rows_excluded ||
      initialRows.rows_outside_block !== nextRows.rows_outside_block)
  )
    changes.push('The number of skipped rows changed.');
  return changes;
}

export function RevisionEvidence({
  revision,
  evidence,
  original,
}: {
  revision: SourceProfileRevision;
  evidence: Evidence;
  original?: Evidence;
}) {
  const { preview, inspection, vessels, busy, failed, mismatch } = evidence;
  if (mismatch || (preview && !original && preview.sha256 !== revision.example_sha256)) {
    return (
      <CommandError error="These bytes do not match the proposal. Restage the original example." />
    );
  }
  if (failed) {
    if (preview?.refusal)
      return <LayoutRefusalAlert title="Preview refused" refusal={preview.refusal} />;
    const bound = boundRefusal(failed.error);
    if (bound) return <LayoutRefusalAlert title="Too large to preview" refusal={bound} />;
    if (isAPIError(failed.error) && failed.error.status === 404) {
      return <CommandError error="The staged file is unavailable. Stage the file again." />;
    }
    return <LoadError error={failed.error} onRetry={() => void failed.refetch()} />;
  }
  if (busy || !preview || !inspection) return <Skeleton className="h-24" />;
  if (original && preview.sha256 === revision.example_sha256) {
    return <CommandError error="These are the example bytes. Choose another export." />;
  }
  const { accounting } = preview;
  const changes = original && differences(original, evidence);
  const partial = changes?.length || preview.refusal || vessels?.refusal || inspection.refusal;
  const columns = revision.layout.columns;
  const times = new Set(
    Array.isArray(columns)
      ? columns.flatMap((column, index) => (asRecord(column)?.role === 'time' ? [index] : []))
      : []
  );
  const questions = inspection.proposal?.questions ?? [];
  return (
    <div className="min-w-0 space-y-3">
      {changes && (
        <Alert variant={partial ? 'warning' : 'success'}>
          <AlertTitle>
            {partial
              ? 'Partial or refused coverage · review before batch use'
              : 'Second export matches the example layout'}
          </AlertTitle>
          <AlertDescription>
            {changes.map((change) => (
              <div key={change}>{change}</div>
            ))}
          </AlertDescription>
        </Alert>
      )}
      {inspection.refusal && (
        <LayoutRefusalAlert title="Inspection refused" refusal={inspection.refusal} />
      )}
      {vessels?.refusal && (
        <LayoutRefusalAlert title="Vessels could not be listed" refusal={vessels.refusal} />
      )}
      <div className="flex flex-wrap gap-x-4 text-sm">
        {inspection.sheets.flatMap((sheet) =>
          sheet.tables.map((table) => (
            <span key={sheet.name + tableSpan(table)}>
              {sheet.name} · {tableSpan(table)}
              {sheet.name === accounting?.sheet &&
                table.header_row === accounting.header_row &&
                ' · Selected'}
            </span>
          ))
        )}
        {vessels?.series.map(({ label, row_count }) => (
          <span key={label}>
            Vessel {label} · {row_count} rows
            {asRecord(revision.layout.series)?.select === label && ' · Selected'}
          </span>
        ))}
      </div>
      <LayoutReviewPreview
        preview={preview}
        stale={false}
        zone={revision.example_timezone ?? ''}
        rule={({ binding, column_position, first, last }) => (
          <span>
            {binding?.unit?.symbol ?? '—'} · Table column {column_position + 1} · Rows {first.row}–
            {last.row}
          </span>
        )}
      />
      {questions.length > 0 && (
        <section className="text-sm">
          <h4 className="font-medium">Inspection questions</h4>
          {questions.map((q) => (
            <div key={q.id}>
              {questionHeading(q.kind)} · {q.options.map((o) => o.label).join(' / ')}
              {q.evidence.map(
                (cell) => ` · Row ${cell.row}, table column ${cell.column + 1}: ${cell.text}`
              )}
            </div>
          ))}
        </section>
      )}
      <LayoutReviewCells
        sample={inspection.sample}
        headerRow={accounting?.header_row ?? inspection.header_row}
        unitsRow={accounting?.units_row ?? null}
        unreadRows={new Set(accounting?.unread_row_numbers)}
        unreadSample={accounting?.unread_sample ?? []}
        blocks={accounting?.block_sample}
        timeColumns={times}
        coordinates
      />
      {!!accounting?.unread_row_numbers.length && (
        <div className="text-sm">Unread rows · {accounting.unread_row_numbers.join(', ')}</div>
      )}
    </div>
  );
}
