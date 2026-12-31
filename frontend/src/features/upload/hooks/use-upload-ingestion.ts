import { useEffect, useRef, useState } from 'react';
import { useIngestionCommand } from '@/hooks/use-ingestion-command';
import { type IngestionJobDetail, ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import type {
  BoundUploadDestination,
  FileUploadAcceptedResponse,
  FileUploadResponse,
  UploadDestinationAccepted,
} from '@/lib/api/endpoints/upload';
import { isAccessRefusal } from '@/lib/api/errors';
import {
  MAX_FAILED_STATUS_READS,
  OPEN_JOB_STATUSES,
  pollingFailureDelay,
  TERMINAL_JOB_STATUSES,
} from '@/lib/ingestion-polling';

export interface DestinationPlace {
  studyName: string;
  unitLabel: string;
}

export type UploadCompletion = Pick<
  FileUploadResponse,
  | 'run_id'
  | 'filename'
  | 'is_duplicate'
  | 'rows_processed'
  | 'columns_detected'
  | 'time_ranges'
  | 'resolution_status'
> &
  Partial<Pick<NonNullable<IngestionJobDetail['result']>, 'excel_time_rows' | 'omitted_readings'>>;

export interface QueuedUpload {
  job_id: string;
  filename: string;
  status: string;
  run: FileUploadAcceptedResponse | null;
  destination: UploadDestinationAccepted | null;
  place: DestinationPlace | null;
}

const INITIAL_POLL_DELAY_MS = 1000;
const MAX_POLL_DELAY_MS = 5000;

export function useUploadIngestion({
  scopeKey,
  initialUpload = null,
  onUploadComplete,
  onDestinationBound,
  onStatusUnavailableChange,
  setUploadMessage,
}: {
  scopeKey: string;
  initialUpload?: QueuedUpload | null;
  onUploadComplete?: (success: boolean, fileName?: string) => void;
  onDestinationBound?: (destination: BoundUploadDestination) => void;
  onStatusUnavailableChange?: (unavailable: boolean) => void;
  setUploadMessage: (message: string | null) => void;
}) {
  const [acceptedUpload, setAcceptedUpload] = useState<QueuedUpload | null>(initialUpload);
  const [jobDetail, setJobDetail] = useState<IngestionJobDetail | null>(null);
  const [boundDestination, setBoundDestination] = useState<BoundUploadDestination | null>(null);
  const [backendResponse, setBackendResponse] = useState<UploadCompletion | null>(null);
  const [pollError, setPollError] = useState<unknown>(null);
  const [isPolling, setIsPolling] = useState(false);
  const pollNowRef = useRef<() => void>(() => {});
  const ingestion = useIngestionCommand();
  const acceptedScope = useRef(scopeKey);
  const onUploadCompleteRef = useRef(onUploadComplete);
  const onDestinationBoundRef = useRef(onDestinationBound);
  onUploadCompleteRef.current = onUploadComplete;
  onDestinationBoundRef.current = onDestinationBound;

  useEffect(() => {
    if (ingestion.error) setUploadMessage(`Retry could not be queued: ${ingestion.error}`);
  }, [ingestion.error, setUploadMessage]);

  useEffect(() => {
    onStatusUnavailableChange?.(pollError !== null);
    return () => onStatusUnavailableChange?.(false);
  }, [pollError, onStatusUnavailableChange]);

  useEffect(() => {
    if (acceptedUpload && acceptedScope.current !== scopeKey) {
      setAcceptedUpload(null);
      setJobDetail(null);
      setBackendResponse(null);
      setBoundDestination(null);
      setUploadMessage(null);
      setPollError(null);
    }
  }, [acceptedUpload, scopeKey, setUploadMessage]);

  useEffect(() => {
    if (!acceptedUpload || acceptedScope.current !== scopeKey) return;

    setPollError(null);
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | null = null;
    let delay = INITIAL_POLL_DELAY_MS;
    let successDelay = INITIAL_POLL_DELAY_MS;
    let failures = 0;
    let paused = false;
    let requestInFlight = false;
    let stopped = false;

    const schedule = () => {
      if (stopped || paused || controller.signal.aborted) return;
      timer = setTimeout(() => void poll(), delay);
    };

    const poll = async () => {
      if (requestInFlight || stopped || controller.signal.aborted) return;
      requestInFlight = true;
      setIsPolling(true);
      try {
        const job = await ingestionsAPI.get(acceptedUpload.job_id, {
          signal: controller.signal,
        });
        if (stopped) return;
        failures = 0;
        paused = false;
        setPollError(null);
        setJobDetail(job);
        if (TERMINAL_JOB_STATUSES.has(job.status)) {
          stopped = true;
          const result =
            job.status === 'completed' || job.status === 'superseded' ? (job.result ?? null) : null;
          if (result && !acceptedUpload.destination) {
            setBackendResponse({
              ...result,
              is_duplicate: acceptedUpload.run?.is_duplicate ?? false,
            });
            setUploadMessage(null);
            onUploadCompleteRef.current?.(true, result.filename);
          } else if (result && acceptedUpload.destination) {
            // Bound only on the worker's word: the receipt approved a destination, the result
            // carries the binding it published.
            const bound = result.destination ?? null;
            setBoundDestination(bound);
            setUploadMessage(null);
            if (bound) {
              onDestinationBoundRef.current?.(bound);
            }
            onUploadCompleteRef.current?.(true, result.filename);
          } else {
            onUploadCompleteRef.current?.(false, acceptedUpload.filename);
          }
          return;
        }
        if (!OPEN_JOB_STATUSES.has(job.status)) return;
        successDelay = Math.min(successDelay * 2, MAX_POLL_DELAY_MS);
        delay = successDelay;
      } catch (error: unknown) {
        if (controller.signal.aborted) return;
        setPollError(error);
        failures += 1;
        paused = isAccessRefusal(error) || failures >= MAX_FAILED_STATUS_READS;
        delay = pollingFailureDelay(failures);
      } finally {
        requestInFlight = false;
        setIsPolling(false);
      }
      schedule();
    };

    const refreshNow = () => {
      if (paused || document.visibilityState === 'hidden') return;
      if (timer) clearTimeout(timer);
      void poll();
    };

    pollNowRef.current = () => {
      paused = false;
      failures = 0;
      delay = INITIAL_POLL_DELAY_MS;
      refreshNow();
    };
    timer = setTimeout(() => void poll(), delay);
    document.addEventListener('visibilitychange', refreshNow);
    window.addEventListener('focus', refreshNow);
    window.addEventListener('online', refreshNow);
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
      controller.abort();
      pollNowRef.current = () => {};
      document.removeEventListener('visibilitychange', refreshNow);
      window.removeEventListener('focus', refreshNow);
      window.removeEventListener('online', refreshNow);
    };
  }, [acceptedUpload, scopeKey, setUploadMessage]);

  async function retryJob(): Promise<void> {
    if (!acceptedUpload || !jobDetail?.retry_allowed) return;
    const retried = await ingestion.retry(acceptedUpload.job_id);
    if (!retried) return;
    setJobDetail((current) =>
      current
        ? {
            ...current,
            status: retried.status,
            current_step: retried.current_step,
            failure_kind: null,
            error_code: null,
            safe_error_message: null,
            retry_allowed: false,
            completed_at: null,
          }
        : current
    );
    setAcceptedUpload((current) => (current ? { ...current, status: retried.status } : current));
  }

  const isFinished = jobDetail !== null && TERMINAL_JOB_STATUSES.has(jobDetail.status);
  const isTerminalFailure = jobDetail?.status === 'failed' || jobDetail?.status === 'dead_letter';
  const isBoundOutcome =
    acceptedUpload !== null &&
    acceptedUpload.destination !== null &&
    isFinished &&
    !isTerminalFailure;
  const isUnreportedOutcome =
    acceptedUpload !== null &&
    acceptedUpload.destination === null &&
    isFinished &&
    !isTerminalFailure &&
    !backendResponse;
  const isProcessing = acceptedUpload !== null && !backendResponse && !isFinished;
  return {
    acceptedUpload,
    setAcceptedUpload,
    jobDetail,
    setJobDetail,
    boundDestination,
    setBoundDestination,
    backendResponse,
    setBackendResponse,
    pollError,
    setPollError,
    acceptedScope,
    isRetrying: ingestion.busy,
    retryJob,
    isTerminalFailure,
    isBoundOutcome,
    isUnreportedOutcome,
    isProcessing,
    statusRead: { error: pollError, retry: () => pollNowRef.current(), fetching: isPolling },
  };
}
