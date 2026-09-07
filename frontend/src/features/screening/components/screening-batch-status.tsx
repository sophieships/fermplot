'use client';

import Link from 'next/link';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { isAPIError } from '@/lib/api/errors';
import type { ScreeningBatch, ScreeningResult } from '@/lib/validation/screening.schema';
import { useScreeningBatch, useScreeningResult } from '../hooks/use-screening-batch';
import { SCREENING_FAILURE_CODE, SCREENING_MODE_LABEL } from '../lib/screening-import';

const STATE_CLASS: Record<ScreeningBatch['state'], string> = {
  previewed: 'bg-status-neutral-bg text-status-neutral',
  queued: 'bg-info-bg text-info',
  running: 'bg-status-running-bg text-status-running',
  published: 'bg-success-bg text-success',
  failed: 'bg-error-bg text-error',
};

const STATE_TEXT: Record<ScreeningBatch['state'], string> = {
  previewed: 'Previewed. Nothing is written until it is committed.',
  queued: 'Admitted and waiting for a worker. Nothing is written yet.',
  running: 'Publishing in one transaction. A refusal leaves no partial study.',
  published: 'Published. Its result manifest is permanent.',
  failed: 'Failed. Nothing from this batch was written.',
};

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="space-y-0.5">
      <dt className="text-muted-foreground text-xs">{label}</dt>
      <dd className="font-mono text-sm tabular-nums">{value}</dd>
    </div>
  );
}

function ResultManifest({ result }: { result: ScreeningResult }) {
  const { counts, mode, study, items } = result.manifest;
  return (
    <section aria-labelledby="screening-result-heading" className="space-y-3">
      <h3 id="screening-result-heading" className="text-sm font-medium">
        What this import wrote
      </h3>
      <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3">
        <Fact label="Source rows" value={counts.rows.toLocaleString('en-GB')} />
        <Fact label="Runs created" value={counts.runs_created.toLocaleString('en-GB')} />
        <Fact label="Runs affected" value={counts.runs_affected.toLocaleString('en-GB')} />
        <Fact label="Samples" value={counts.samples.toLocaleString('en-GB')} />
        <Fact label="Acquisitions" value={counts.acquisitions.toLocaleString('en-GB')} />
        <Fact label="Assay results" value={counts.assay_results.toLocaleString('en-GB')} />
      </dl>
      {mode === 'sample_assay:v1' && (
        <p className="text-muted-foreground text-sm" data-testid="assay-no-runs">
          A sample assay import creates no run and no condition: each row appended one
          acquisition to a sample that already existed.
        </p>
      )}
      {study.record_revision && study.context_revision && (
        <p className="text-muted-foreground text-sm">
          The study advanced to record revision{' '}
          <span className="font-mono tabular-nums">{study.record_revision}</span> and context
          revision <span className="font-mono tabular-nums">{study.context_revision}</span>.
        </p>
      )}
      <div className="overflow-x-auto rounded-md border">
        <table className="w-full min-w-[36rem] text-sm">
          <caption className="text-muted-foreground px-3 py-2 text-left text-xs">
            One row per source row, with the identities it published.
          </caption>
          <thead>
            <tr className="border-b text-left">
              <th scope="col" className="px-3 py-2 font-medium">
                Row
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Plate
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Well
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Sample
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Acquisition
              </th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={item.source_row_number} className="border-b last:border-b-0">
                <td className="px-3 py-2 font-mono text-xs tabular-nums">
                  {item.source_row_number}
                </td>
                <td className="px-3 py-2 font-mono text-xs">{item.plate_key}</td>
                <td className="px-3 py-2 font-mono text-xs">{item.well}</td>
                <td className="px-3 py-2 font-mono text-xs">{item.sample_id}</td>
                <td className="px-3 py-2 font-mono text-xs">{item.acquisition_id}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/**
 * Durable state for one batch id. The id lives in the URL, so closing the tab mid-publication
 * loses nothing: reopening the link reads the same batch and, once it is published, its
 * permanent result.
 */
export function ScreeningBatchStatus({ batchId, experimentId }: { batchId: string; experimentId: string }) {
  const batch = useScreeningBatch(batchId);
  const published = batch.data?.state === 'published';
  const result = useScreeningResult(batchId, published);
  if (batch.error) {
    return (
      <Alert variant="error" className="flex items-center gap-3">
        <AlertDescription className="flex-1">
          {isAPIError(batch.error) && [401, 403, 404].includes(batch.error.status)
            ? 'This import is unavailable in this workspace.'
            : 'The current import state could not be verified. Retry to read its current status.'}
        </AlertDescription>
        <Button variant="outline" size="sm" onClick={() => void batch.refetch()}>
          Retry
        </Button>
      </Alert>
    );
  }
  if (!batch.data) {
    return (
      <p className="text-muted-foreground text-sm" role="status">
        Reading import {batchId}…
      </p>
    );
  }
  const data = batch.data;
  if (data.experiment_id !== experimentId) {
    return <Alert variant="info"><AlertDescription>
      This import belongs to a different study.{' '}
      <Link className="text-primary underline underline-offset-4"
        href={`/experiments/${encodeURIComponent(data.experiment_id)}/imports?batch=${encodeURIComponent(data.id)}`}>
        Open this import in its study
      </Link>
    </AlertDescription></Alert>;
  }
  return (
    <section aria-labelledby="screening-batch-heading" className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="screening-batch-heading" className="text-sm font-medium">
          Import batch
        </h2>
        <Badge variant="status" className={`border-current/25 ${STATE_CLASS[data.state]}`}>
          {data.state}
        </Badge>
        <span className="text-muted-foreground font-mono text-xs">{data.id}</span>
      </div>
      <p className="text-sm" role="status" data-testid="batch-state-text">
        {STATE_TEXT[data.state]}
      </p>
      <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
        <Fact label="Mode" value={SCREENING_MODE_LABEL[data.mode]} />
        <Fact label="Plate format" value={`${data.plate_format} wells`} />
        <Fact label="Rows" value={data.row_count.toLocaleString('en-GB')} />
        <Fact label="Problems" value={data.problem_count.toLocaleString('en-GB')} />
      </dl>
      {data.failure_code && (
        <Alert variant="error">
          <AlertDescription data-testid="batch-failure">
            {SCREENING_FAILURE_CODE[data.failure_code] ??
              'Publication was refused and nothing was written.'}{' '}
            <span className="font-mono text-xs">{data.failure_code}</span>
          </AlertDescription>
        </Alert>
      )}
      {published && result.data && <ResultManifest result={result.data} />}
      {published && Boolean(result.error) && (
        <Alert variant="warning" className="flex items-center gap-3">
          <AlertDescription className="flex-1">
            The result manifest could not be read. It is permanent, so retrying is safe.
          </AlertDescription>
          <Button variant="outline" size="sm" onClick={() => void result.refetch()}>
            Retry
          </Button>
        </Alert>
      )}
    </section>
  );
}
