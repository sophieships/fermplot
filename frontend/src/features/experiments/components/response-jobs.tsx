'use client';

import { useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import type { ResponseJob, ResponseJobState } from '@/lib/validation/experiment-responses.schema';
import { JOB_PAGE_SIZE } from '@/lib/validation/experiment-responses.schema';
import type { PreparedResponse } from '@/lib/validation/prepared-study.schema';
import { designSelectClass } from '../lib/design-utils';
import {
  isJobActive,
  type useResponseJobCommand,
  useResponseJob,
  useResponseJobs,
} from '../hooks/use-response-jobs';
import { JOB_STATE_LABELS } from '../lib/results-display';

const STATE_FILTERS: readonly ResponseJobState[] = [
  'queued',
  'running',
  'succeeded',
  'failed',
  'cancelled',
];

function JobRow({
  job,
  responses,
  runNames,
  canCancel,
  busy,
  onCancel,
  onInspect,
}: {
  job: ResponseJob;
  responses: readonly PreparedResponse[];
  runNames: ReadonlyMap<string, string>;
  canCancel: boolean;
  busy: boolean;
  onCancel: (job: ResponseJob) => void;
  onInspect: (jobId: string) => void;
}) {
  const label =
    responses.find((response) => response.id === job.response_id)?.label ?? job.response_id;
  const runName = runNames.get(job.run_id) ?? job.run_id;
  return (
    <tr>
      <th scope="row" className="max-w-56 px-3 py-2 text-left font-medium">
        <span className="block truncate" title={runName}>
          {runName}
        </span>
        <span className="text-muted-foreground block max-w-full truncate text-xs" title={label}>
          {label}
        </span>
      </th>
      <td className="px-3 py-2">
        {JOB_STATE_LABELS[job.state]}
        {job.failure_code && (
          <span className="text-muted-foreground block text-xs break-words">
            {job.failure_code}
          </span>
        )}
        {job.cancel_requested_at && job.state === 'running' && (
          <span className="text-muted-foreground block text-xs">Cancellation requested</span>
        )}
      </td>
      <td className="px-3 py-2 font-mono tabular-nums">{job.attempt_count}</td>
      <td className="px-3 py-2 text-xs">{job.created_at}</td>
      <td className="px-3 py-2">
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            aria-label={`Inspect job for ${runName}`}
            onClick={() => onInspect(job.id)}
          >
            Inspect
          </Button>
          {canCancel && isJobActive(job) && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={busy || job.cancel_requested_at !== null}
              aria-label={`Cancel job for ${runName}`}
              onClick={() => onCancel(job)}
            >
              Cancel
            </Button>
          )}
        </div>
      </td>
    </tr>
  );
}

function JobDetail({ jobId, enabled }: { jobId: string; enabled: boolean }) {
  const query = useResponseJob(jobId, enabled);
  const job = query.data;
  if (query.error)
    return (
      <Alert variant="error">
        <AlertDescription>This job could not be read. Reload the jobs list.</AlertDescription>
      </Alert>
    );
  if (!job)
    return (
      <p role="status" className="text-muted-foreground text-sm">
        Loading job…
      </p>
    );
  return (
    <dl
      aria-label="Job detail"
      className="grid grid-cols-2 gap-x-4 gap-y-2 rounded-md border p-3 text-sm sm:grid-cols-3"
    >
      <div>
        <dt className="text-muted-foreground text-xs">State</dt>
        <dd>{JOB_STATE_LABELS[job.state]}</dd>
      </div>
      <div>
        <dt className="text-muted-foreground text-xs">Attempts</dt>
        <dd className="font-mono tabular-nums">{job.attempt_count}</dd>
      </div>
      <div>
        <dt className="text-muted-foreground text-xs">Control revision</dt>
        <dd className="font-mono tabular-nums">{job.control_revision}</dd>
      </div>
      <div>
        <dt className="text-muted-foreground text-xs">Batch</dt>
        <dd className="truncate font-mono text-xs" title={job.batch_id}>
          {job.batch_id}
        </dd>
      </div>
      <div>
        <dt className="text-muted-foreground text-xs">Finished</dt>
        <dd className="text-xs">{job.finished_at ?? 'Not finished'}</dd>
      </div>
      <div>
        <dt className="text-muted-foreground text-xs">Failure</dt>
        <dd className="text-xs break-words">{job.failure_code ?? 'None'}</dd>
      </div>
      {job.result && (
        <div className="col-span-2 sm:col-span-3">
          <dt className="text-muted-foreground text-xs">Execution</dt>
          <dd className="font-mono text-xs break-all">
            {job.result.analysis_run_id} · {job.result.analysis_result_id}
          </dd>
        </div>
      )}
      <p className="text-muted-foreground col-span-2 text-xs sm:col-span-3">
        A succeeded job does not make a cell current. The matrix cell owns freshness.
      </p>
    </dl>
  );
}

export function ResponseJobsPanel({
  experimentId,
  responses,
  runNames,
  canCancel,
  command,
  active,
}: {
  experimentId: string;
  responses: readonly PreparedResponse[];
  runNames: ReadonlyMap<string, string>;
  canCancel: boolean;
  command: ReturnType<typeof useResponseJobCommand>;
  active: boolean;
}) {
  const [offset, setOffset] = useState(0);
  const [state, setState] = useState<ResponseJobState | ''>('');
  const [inspected, setInspected] = useState<string | null>(null);
  const query = useResponseJobs(experimentId, offset, state || undefined, active);
  const page = query.data;
  return (
    <section aria-label="Response jobs" className="min-w-0 space-y-3">
      <div className="flex flex-wrap items-end gap-3">
        <div className="space-y-1">
          <Label htmlFor="job-state-filter">Job state</Label>
          <select
            id="job-state-filter"
            className={`${designSelectClass} w-auto`}
            value={state}
            onChange={(event) => {
              setState(event.target.value as ResponseJobState | '');
              setOffset(0);
            }}
          >
            <option value="">Every state</option>
            {STATE_FILTERS.map((value) => (
              <option key={value} value={value}>
                {JOB_STATE_LABELS[value]}
              </option>
            ))}
          </select>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={query.isFetching}
          onClick={() => void query.refetch()}
        >
          {query.isFetching ? 'Reloading…' : 'Reload jobs'}
        </Button>
      </div>
      {Boolean(query.error) && (
        <Alert variant="error">
          <AlertDescription>
            Could not load the job list.{' '}
            <Button variant="outline" size="sm" onClick={() => void query.refetch()}>
              Retry
            </Button>
          </AlertDescription>
        </Alert>
      )}
      {!page ? (
        !query.error && (
          <p role="status" className="text-muted-foreground text-sm">
            Loading jobs…
          </p>
        )
      ) : page.jobs.length ? (
        <>
          <div
            className="overflow-x-auto rounded-md border bg-card"
            role="region"
            aria-label="Job list"
            tabIndex={0}
          >
            <table className="w-full min-w-[640px] text-left text-sm">
              <caption className="sr-only">
                Response computation jobs, newest first, with their durable state
              </caption>
              <thead className="text-muted-foreground border-b text-xs">
                <tr>
                  {['Run and response', 'State', 'Attempts', 'Requested', 'Actions'].map(
                    (heading) => (
                      <th key={heading} scope="col" className="px-3 py-2 font-medium">
                        {heading}
                      </th>
                    )
                  )}
                </tr>
              </thead>
              <tbody className="divide-y">
                {page.jobs.map((job) => (
                  <JobRow
                    key={job.id}
                    job={job}
                    responses={responses}
                    runNames={runNames}
                    canCancel={canCancel}
                    busy={command.busy}
                    onCancel={(target) =>
                      void command.run({ kind: 'cancel', jobId: target.id, etag: target.etag })
                    }
                    onInspect={(jobId) => setInspected(jobId === inspected ? null : jobId)}
                  />
                ))}
              </tbody>
            </table>
          </div>
          <nav aria-label="Job pages" className="flex flex-wrap items-center gap-3">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - JOB_PAGE_SIZE))}
            >
              Previous
            </Button>
            <span className="text-muted-foreground text-xs">
              {page.jobs.length} of {page.total} jobs
            </span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={offset + JOB_PAGE_SIZE >= page.total}
              onClick={() => setOffset(offset + JOB_PAGE_SIZE)}
            >
              Next
            </Button>
          </nav>
          {inspected && <JobDetail jobId={inspected} enabled={active} />}
        </>
      ) : (
        <p className="text-muted-foreground rounded-md border p-6 text-sm">
          No job matches this filter.
        </p>
      )}
    </section>
  );
}
