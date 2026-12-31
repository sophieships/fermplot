import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import { EXCEL_TIME_GUIDANCE, ExcelTimeNote } from '@/components/excel-time-note';
import { LoadError } from '@/components/load-error';
import { TablePagination } from '@/components/table-pagination';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { CommandError } from '@/features/upload/components/layout-review-approve';
import type { BatchFile, BatchReason } from '@/lib/api/endpoints/source-files';
import { countLabel } from '@/lib/count-label';
import { downloadFile } from '@/lib/download';
import { importText } from '@/lib/import-message';
import { humanizeCode } from '@/lib/status';
import { useBatchIngest } from '../hooks/use-batch-ingest';
import { failuresCsv } from '../lib/batch-failures';

const STATUSES = ['ingested', 'failed', 'skipped', 'ingesting', 'pending'] as const;
const FILES_SHOWN = 50;

function ExcelTimes({ files }: { files: readonly BatchFile[] }) {
  const [offset, setOffset] = useState(0);
  const affected = files.flatMap(({ position, filename, excel_time_rows: rows }) =>
    rows ? [{ position, filename, rows }] : []
  );
  if (!affected.length) return null;
  if (affected.length === 1) {
    const [file] = affected;
    return <ExcelTimeNote rows={file.rows} filename={file.filename} />;
  }
  const lastPage = Math.floor((affected.length - 1) / FILES_SHOWN) * FILES_SHOWN;
  const start = Math.min(offset, lastPage);
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-semibold">Excel timestamps less than 1 millisecond apart</h2>
      <p className="text-sm">{EXCEL_TIME_GUIDANCE}</p>
      <TablePagination
        label="Excel timestamp pages"
        offset={start}
        limit={FILES_SHOWN}
        total={affected.length}
        onOffsetChange={setOffset}
      />
      <ul aria-label="Affected files" className="divide-y rounded-md border text-sm">
        {affected.slice(start, start + FILES_SHOWN).map(({ position, filename, rows }) => (
          <li key={position} className="flex flex-wrap justify-between gap-x-4 px-3 py-1">
            <span className="font-mono [overflow-wrap:anywhere]">{filename}</span>
            <span className="tabular-nums">
              Rows {rows[0]} and {rows[1]}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function ReasonLine({ reason, files }: { reason: BatchReason; files: readonly BatchFile[] }) {
  const [open, setOpen] = useState(false);
  const label = importText(reason.code);
  return (
    <li className="p-2">
      <Button
        type="button"
        variant="ghost"
        className="h-auto max-w-full text-left whitespace-normal"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <span className="font-mono tabular-nums">{reason.count}</span>
        <span className="text-muted-foreground">{humanizeCode(reason.status)}</span>
        {label}
      </Button>
      {open && (
        <ul className="space-y-1 px-4 pb-2 text-sm">
          {files
            .slice(0, FILES_SHOWN)
            .map(({ position, filename, reason: why, source_file_id, timezone, run_id }) => (
              <li key={position} className="[overflow-wrap:anywhere]">
                <span className="font-mono">{filename}</span>
                {(why?.code === 'clock_review_required' ||
                  why?.code === 'sample_results_conflict') && (
                  <Link
                    className="ml-2 underline"
                    to="/upload"
                    search={{
                      review: source_file_id,
                      zone: timezone ?? undefined,
                      run_id: run_id ?? undefined,
                    }}
                  >
                    Review file
                  </Link>
                )}
                {why?.row != null && `, row ${why.row}`}
                {why?.column != null && `, column ${why.column}`}
                {why?.cell != null && `, cell "${why.cell}"`}
                {why?.message && <span className="text-muted-foreground block">{why.message}</span>}
              </li>
            ))}
          {files.length > FILES_SHOWN && <li>{files.length - FILES_SHOWN} more in the CSV</li>}
        </ul>
      )}
    </li>
  );
}

/** A planned batch: its ingest steps run until no file is pending, then its counts and reasons. */
export function BatchOutcome({ batchId }: { batchId: string }) {
  const ingest = useBatchIngest(batchId);
  const batch = ingest.outcome.data;
  const { error, refetch } = ingest.outcome;
  const loadError = error ? <LoadError error={error} onRetry={() => void refetch()} /> : null;
  const resume = ingest.error && !ingest.sending && (
    <Button
      type="button"
      variant="outline"
      className="self-start"
      onClick={() => void ingest.resume()}
    >
      Resume
    </Button>
  );
  if (!batch) {
    if (!ingest.error && !error) return <Skeleton className="h-40" />;
    return (
      <div className="flex flex-col gap-4">
        <CommandError error={ingest.error} />
        {loadError}
      </div>
    );
  }
  const total = STATUSES.reduce((sum, status) => sum + batch[status], 0);
  const reasons = [...batch.reasons].sort((a, b) => b.count - a.count);
  const download = () =>
    downloadFile(
      new Blob([failuresCsv(batch.files)], { type: 'text/csv;charset=utf-8' }),
      `batch-${batchId}-failures.csv`
    );
  return (
    <div className="flex flex-col gap-4">
      <progress
        className="w-full"
        aria-label="Ingest progress"
        max={Math.max(total, 1)}
        value={total - batch.pending - batch.ingesting}
      />
      <dl role="status" className="flex flex-wrap gap-x-8 gap-y-2 text-sm">
        {STATUSES.map((status) => (
          <div key={status}>
            <dt className="text-muted-foreground">{humanizeCode(status)}</dt>
            <dd className="font-mono text-lg tabular-nums">{batch[status]}</dd>
          </div>
        ))}
      </dl>
      <CommandError error={ingest.error} />
      {resume}
      {loadError}
      {reasons.length > 0 && (
        <section className="space-y-2">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-lg font-semibold">Reasons</h2>
            <Button type="button" variant="outline" size="sm" onClick={download}>
              Download CSV
            </Button>
          </div>
          <ul aria-label="Reasons" className="divide-y rounded-md border">
            {reasons.map((reason) => (
              <ReasonLine
                key={`${reason.status}:${reason.code}`}
                reason={reason}
                files={batch.files.filter(
                  (file) => file.status === reason.status && file.reason?.code === reason.code
                )}
              />
            ))}
          </ul>
        </section>
      )}
      {batch.files.map((file) =>
        file.omitted_readings ? (
          <p key={file.position} className="text-warning text-sm">
            {file.filename} · {countLabel(file.omitted_readings, 'reading')} left out
          </p>
        ) : null
      )}
      <ExcelTimes key={batchId} files={batch.files} />
    </div>
  );
}
