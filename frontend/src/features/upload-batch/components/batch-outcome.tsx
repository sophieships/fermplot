'use client';

import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { downloadBlob } from '@/features/runs/lib/export';
import { CommandError } from '@/features/upload/components/layout-review-approve';
import { getApiErrorMessage } from '@/lib/error-utils';
import { humanizeCode } from '@/lib/status';
import type { BatchFile, BatchReason } from '@/lib/validation/source-file-batches.schema';
import { useBatchIngest } from '../hooks/use-batch-ingest';
import { failuresCsv } from '../lib/batch-failures';
import { BATCH_ROW_MESSAGES } from '../lib/batch-rows';

const STATUSES = ['ingested', 'failed', 'skipped', 'ingesting', 'pending'] as const;
const FILES_SHOWN = 50;

function ReasonLine({ reason, files }: { reason: BatchReason; files: readonly BatchFile[] }) {
  const [open, setOpen] = useState(false);
  const label = BATCH_ROW_MESSAGES[reason.code] ?? humanizeCode(reason.code);
  return (
    <li className="p-2">
      <Button type="button" variant="ghost" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="font-mono tabular-nums">{reason.count}</span>
        <span className="text-muted-foreground">{humanizeCode(reason.status)}</span>
        {label}
      </Button>
      {open && (
        <ul className="space-y-1 px-4 pb-2 text-sm">
          {files.slice(0, FILES_SHOWN).map(({ position, filename, reason: why }) => (
            <li key={position} className="[overflow-wrap:anywhere]">
              <span className="font-mono">{filename}</span>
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
  const { error } = ingest.outcome;
  const failure = ingest.error ?? (error ? getApiErrorMessage(error) : null);
  const resume = failure && !ingest.sending && (
    <Button
      type="button"
      variant="outline"
      className="self-start"
      onClick={() => void ingest.resume()}
    >
      Resume
    </Button>
  );
  if (!batch) return failure ? <CommandError error={failure} /> : <Skeleton className="h-40" />;
  const total = STATUSES.reduce((sum, status) => sum + batch[status], 0);
  const reasons = [...batch.reasons].sort((a, b) => b.count - a.count);
  const download = () =>
    downloadBlob(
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
      <CommandError error={failure} />
      {resume}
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
    </div>
  );
}
