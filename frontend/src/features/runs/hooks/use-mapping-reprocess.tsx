import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useEffectEvent, useState } from 'react';
import { StatusUnavailable } from '@/components/status-unavailable';
import { useIngestionCommand } from '@/hooks/use-ingestion-command';
import type { IngestionAcceptedResponse } from '@/lib/api/endpoints/ingestions';
import type { MetricMapping } from '@/lib/api/endpoints/metric-mappings';
import type { RequiredChangeReason } from '@/lib/change-reason';
import { OPEN_JOB_STATUSES, pollingFailureMessage } from '@/lib/ingestion-polling';
import { runKeys } from '@/lib/run-query-keys';
import type { DataRevision } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { useRunIngestions } from './use-active-run-ingestion';
import { type CurationJobOutcome, useCurationJob } from './use-curation-job';

function reprocessOutcome(
  status: IngestionAcceptedResponse['status']
): { message: string } | { failure: string } {
  switch (status) {
    case 'pending':
    case 'running':
      return { message: 'Reprocessing the source.' };
    case 'completed':
      return { message: 'Source reprocessed.' };
    case 'superseded':
      return { message: 'A newer reprocess replaced this one.' };
    case 'failed':
      return { failure: 'Reprocessing failed.' };
    case 'dead_letter':
      return { failure: 'Reprocessing stopped after a failure and will not restart by itself.' };
  }
}

function ReprocessStatus({
  id,
  onSettled,
}: {
  id: string;
  onSettled: (outcome: CurationJobOutcome) => void;
}) {
  const job = useCurationJob(id, onSettled);
  return job.unreadable ? (
    <StatusUnavailable error={job.error} retry={job.recheck} fetching={job.rechecking} />
  ) : null;
}

// A layout decision returns only the initiating job. Other sources in this run can
// finish independently, even when that job fails.
function LayoutStatus({
  runId,
  jobId,
  onSettled,
}: {
  runId: string;
  jobId: string;
  onSettled: () => void;
}) {
  const query = useRunIngestions(runId, jobId);
  const settled = useEffectEvent(onSettled);
  const finished = query.isSuccess && query.data.jobs.length === 0;
  useEffect(() => {
    if (finished) settled();
  }, [finished]);
  return query.isError ? (
    <StatusUnavailable
      error={query.error}
      retry={() => void query.refetch()}
      fetching={query.isFetching}
    />
  ) : null;
}

export function useMappingReprocess(
  runId: string,
  onRunDataChanged: (revision?: DataRevision) => void
) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const ingestion = useIngestionCommand();
  const [jobs, setJobs] = useState(new Map<string, MetricMapping>());
  const [layoutJob, setLayoutJob] = useState<string | null>(null);
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  /** Why each confirmed mapping still needs its source reprocessed, by mapping ID. */
  const [owedReprocess, setOwedReprocess] = useState<ReadonlyMap<string, string>>(new Map());

  function owe(mapping: MetricMapping, failure: string) {
    setOwedReprocess((current) => new Map(current).set(mapping.id, failure));
    setMessage(null);
  }

  function refresh(revision?: DataRevision) {
    onRunDataChanged(revision);
    void client.invalidateQueries({ queryKey: runKeys.mappingCount(scopeKey, runId) });
    void client.invalidateQueries({ queryKey: runKeys.dataSourcesAll(scopeKey, runId) });
    void client.invalidateQueries({ queryKey: runKeys.ingestions(scopeKey, runId), exact: true });
  }

  function report(mapping: MetricMapping, job: IngestionAcceptedResponse, revision?: DataRevision) {
    if (!OPEN_JOB_STATUSES.has(job.status)) refresh(revision);
    const outcome = reprocessOutcome(job.status);
    if ('failure' in outcome) {
      owe(mapping, outcome.failure);
      return;
    }
    setOwedReprocess((current) => {
      const next = new Map(current);
      next.delete(mapping.id);
      return next;
    });
    setMessage(`${mapping.original_column} confirmed. ${outcome.message}`);
    if (OPEN_JOB_STATUSES.has(job.status)) {
      setJobs((current) => new Map(current).set(job.id, mapping));
    }
  }

  async function reprocess(
    mapping: MetricMapping,
    body: RequiredChangeReason & { apply_mapping_to_layout?: string }
  ) {
    if (!ingestion.isMounted()) return;
    const job = await ingestion.reprocess(mapping, body, (error) => owe(mapping, error));
    if (!job || !ingestion.isMounted()) return;
    if (body.apply_mapping_to_layout) setLayoutJob(job.id);
    report(mapping, job);
  }

  const monitors = Array.from(jobs, ([id, mapping]) => (
    <ReprocessStatus
      key={id}
      id={id}
      onSettled={(outcome) => {
        setJobs((current) => {
          const next = new Map(current);
          next.delete(id);
          return next;
        });
        if ('error' in outcome) {
          setMessage(pollingFailureMessage(outcome.error));
        } else {
          const { job } = outcome;
          const revision =
            job.status === 'completed' && job.result?.run_id === runId
              ? job.result.data_revision
              : undefined;
          report(mapping, job, revision);
        }
      }}
    />
  ));
  if (layoutJob) {
    monitors.push(
      <LayoutStatus
        key={`layout-${layoutJob}`}
        runId={runId}
        jobId={layoutJob}
        onSettled={() => {
          setLayoutJob(null);
          refresh();
        }}
      />
    );
  }
  const activeIds = new Set(Array.from(jobs.values(), (mapping) => mapping.id));
  const busy = (id: string) => pendingId !== null || activeIds.has(id);
  return { pendingId, setPendingId, busy, message, setMessage, owedReprocess, reprocess, monitors };
}
