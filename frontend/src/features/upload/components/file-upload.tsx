'use client';

import Link from 'next/link';
import type React from 'react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { apiClient } from '@/lib/api';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import {
  type FileKind,
  type FileUploadAcceptedResponse,
  type FileUploadOutcome,
  FileUploadOutcomeSchema,
  type FileUploadResponse,
} from '@/lib/validation/file-upload.schema';
import type { IngestionJobDetail } from '@/lib/validation/ingestion.schema';
import { pollingFailureDelay, pollingMustPause, TERMINAL_JOB_STATUSES } from '../ingestion-polling';
import { StatusUnavailable } from './status-unavailable';

/** Exported: the page header's "Upload files" action is a `<label>` for this input. */
export const FILE_BROWSE_INPUT_ID = 'file-browse-input';

const FILE_KINDS: { value: FileKind; label: string }[] = [
  { value: 'timeseries', label: 'Time-series (continuous)' },
  { value: 'assay', label: 'Offline assay' },
];

const COMMON_TIMEZONES = [
  { value: 'UTC', label: 'UTC' },
  { value: 'America/New_York', label: 'Eastern Time (US)' },
  { value: 'America/Chicago', label: 'Central Time (US)' },
  { value: 'America/Denver', label: 'Mountain Time (US)' },
  { value: 'America/Los_Angeles', label: 'Pacific Time (US)' },
  { value: 'Europe/London', label: 'London (GMT/BST)' },
  { value: 'Europe/Paris', label: 'Central European Time' },
  { value: 'Europe/Berlin', label: 'Berlin (CET/CEST)' },
  { value: 'Asia/Tokyo', label: 'Japan Standard Time' },
  { value: 'Asia/Shanghai', label: 'China Standard Time' },
  { value: 'Asia/Singapore', label: 'Singapore Time' },
  { value: 'Australia/Sydney', label: 'Sydney (AEST/AEDT)' },
];

interface FileUploadProps {
  onUploadComplete?: (success: boolean, fileName?: string) => void;
  onUploadQueued?: (fileName: string) => void;
  scopeKey?: string;
  onStatusUnavailableChange?: (unavailable: boolean) => void;
}

const INITIAL_POLL_DELAY_MS = 1000;
const MAX_POLL_DELAY_MS = 5000;

// A time range is a plain array on the wire (see file-upload.schema.ts); a malformed one drops this row, not the success panel.
function formatTimeRange(range: number[]): string {
  if (range.length < 2) {
    return 'unavailable';
  }
  return `${range[0].toFixed(1)}h - ${range[1].toFixed(1)}h`;
}

export default function FileUpload({
  onUploadComplete,
  onUploadQueued,
  onStatusUnavailableChange,
  scopeKey = 'unscoped',
}: FileUploadProps): React.ReactElement {
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadMessage, setUploadMessage] = useState<string | null>(null);
  const [isDragOver, setIsDragOver] = useState(false);
  const [backendResponse, setBackendResponse] = useState<FileUploadResponse | null>(null);
  const [acceptedUpload, setAcceptedUpload] = useState<FileUploadAcceptedResponse | null>(null);
  const [jobDetail, setJobDetail] = useState<IngestionJobDetail | null>(null);
  const [pollError, setPollError] = useState<unknown>(null);
  const pollNowRef = useRef<() => void>(() => {});
  const [isRetrying, setIsRetrying] = useState(false);
  const [selectedTimezone, setSelectedTimezone] = useState<string>('UTC');
  const [timezoneStatus, setTimezoneStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [fileKind, setFileKind] = useState<FileKind>('timeseries');
  const acceptedScope = useRef(scopeKey);
  const onUploadCompleteRef = useRef(onUploadComplete);
  const onUploadQueuedRef = useRef(onUploadQueued);
  onUploadCompleteRef.current = onUploadComplete;
  onUploadQueuedRef.current = onUploadQueued;

  useEffect(() => {
    onStatusUnavailableChange?.(pollError !== null);
    return () => onStatusUnavailableChange?.(false);
  }, [pollError, onStatusUnavailableChange]);

  useEffect(() => {
    if (acceptedUpload && acceptedScope.current !== scopeKey) {
      setAcceptedUpload(null);
      setJobDetail(null);
      setBackendResponse(null);
      setUploadMessage(null);
      setPollError(null);
    }
  }, [acceptedUpload, scopeKey]);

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
      try {
        const job = await ingestionsAPI.get(acceptedUpload.job_id, {
          signal: controller.signal,
          retry: { times: 1 },
        });
        if (stopped) return;
        failures = 0;
        paused = false;
        setPollError(null);
        setJobDetail(job);
        if (TERMINAL_JOB_STATUSES.has(job.status)) {
          stopped = true;
          if ((job.status === 'completed' || job.status === 'superseded') && job.result) {
            setBackendResponse({
              ...job.result,
              data_source_id: job.data_source_id,
              status: job.status,
              job_id: job.id,
              is_duplicate: acceptedUpload.is_duplicate,
              interpretation: acceptedUpload.interpretation,
            });
            setUploadMessage(null);
            onUploadCompleteRef.current?.(true, job.result.filename);
          } else {
            onUploadCompleteRef.current?.(false, acceptedUpload.filename);
          }
          return;
        }
        successDelay = Math.min(successDelay * 2, MAX_POLL_DELAY_MS);
        delay = successDelay;
      } catch (error: unknown) {
        if (controller.signal.aborted) return;
        setPollError(error);
        paused = pollingMustPause(error);
        delay = pollingFailureDelay(++failures);
      } finally {
        requestInFlight = false;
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
  }, [acceptedUpload, scopeKey]);

  useEffect(() => {
    let cancelled = false;

    async function fetchDefaultTimezone() {
      try {
        const data = await apiClient.get<{ timezone: string }>('/settings/timezone/default');
        const timezone = data.timezone?.trim();
        if (!timezone) throw new Error('Default timezone response was empty');
        if (cancelled) return;
        setSelectedTimezone(timezone);
        setTimezoneStatus('ready');
      } catch (error: unknown) {
        logError(error, { operation: 'fetchDefaultTimezone' });
        if (cancelled) return;
        // UTC is not a safe implicit fallback: clearing the field makes the user choose before upload.
        setSelectedTimezone('');
        setTimezoneStatus('error');
      }
    }
    fetchDefaultTimezone();

    return () => {
      cancelled = true;
    };
  }, []);

  function handleFileChange(event: React.ChangeEvent<HTMLInputElement>): void {
    if (!event.target.files) return;
    const files = Array.from(event.target.files);
    setSelectedFiles((prev) => [...prev, ...files]);
    setUploadMessage(null);
  }

  const handleDrop = useCallback((event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    setIsDragOver(false);
    if (!event.dataTransfer.files) return;
    const files = Array.from(event.dataTransfer.files);
    setSelectedFiles((prev) => [...prev, ...files]);
    setUploadMessage(null);
  }, []);

  const handleDragOver = useCallback((event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    setIsDragOver(true);
  }, []);

  const handleDragLeave = useCallback((event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    setIsDragOver(false);
  }, []);

  async function uploadFile(file: File): Promise<void> {
    const formData = new FormData();
    formData.append('file', file);
    formData.append('timezone', selectedTimezone);
    formData.append('file_kind', fileKind);

    setIsUploading(true);
    setUploadProgress(0);
    setUploadMessage(null);
    setBackendResponse(null);
    setAcceptedUpload(null);
    setJobDetail(null);
    setPollError(null);

    try {
      const data = await apiClient.upload<FileUploadOutcome>('/upload', formData, {
        schema: FileUploadOutcomeSchema,
      });
      setSelectedFiles([]);
      if ('data_revision' in data) {
        setBackendResponse(data);
        setUploadMessage(null);
        onUploadCompleteRef.current?.(true, data.filename);
      } else {
        acceptedScope.current = scopeKey;
        setAcceptedUpload(data);
        setJobDetail(null);
        setUploadMessage(null);
        onUploadQueuedRef.current?.(data.filename);
      }
    } catch (error: unknown) {
      logError(error, { operation: 'uploadFile', fileName: file.name });
      setUploadMessage(`Failed to upload ${file.name}: ${getApiErrorMessage(error)}`);
      onUploadComplete?.(false, file.name);
    } finally {
      setIsUploading(false);
      setUploadProgress(100);
    }
  }

  async function retryJob(): Promise<void> {
    if (!acceptedUpload || !jobDetail?.retry_allowed) return;
    setIsRetrying(true);
    try {
      const retried = await ingestionsAPI.retry(acceptedUpload.job_id);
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
    } catch (error: unknown) {
      logError(error, { operation: 'retryIngestionJob', jobId: acceptedUpload.job_id });
      setUploadMessage(`Retry could not be queued: ${getApiErrorMessage(error)}`);
    } finally {
      setIsRetrying(false);
    }
  }

  async function handleUpload(): Promise<void> {
    if (selectedFiles.length === 0) {
      setUploadMessage('Please select a file to upload.');
      return;
    }
    if (timezoneStatus === 'loading') {
      setUploadMessage('Wait for the default timezone to finish loading.');
      return;
    }
    if (!selectedTimezone) {
      setUploadMessage('Select a data timezone before uploading.');
      return;
    }
    await uploadFile(selectedFiles[0]);
  }

  function removeFile(fileName: string): void {
    setSelectedFiles((prev) => prev.filter((file) => file.name !== fileName));
  }

  const isSuccess = backendResponse !== null;
  const isTerminalFailure = jobDetail?.status === 'failed' || jobDetail?.status === 'dead_letter';
  const isProcessing = acceptedUpload !== null && !backendResponse && !isTerminalFailure;
  const dropZoneClasses = isDragOver
    ? 'border-primary bg-primary/10'
    : 'border-muted-foreground/30 hover:border-muted-foreground/50 bg-background';

  return (
    <div className="rounded-lg border bg-card p-6 shadow-sm">
      {/* biome-ignore lint/a11y/noStaticElementInteractions: Drop zone uses label/input for keyboard access */}
      <div
        onDrop={handleDrop}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        className={`rounded-md border-2 border-dashed p-8 text-center transition-colors duration-200 ease-in-out ${dropZoneClasses}`}
      >
        {/* sr-only, not hidden: `display: none` removes the input from the tab order. */}
        <input
          type="file"
          multiple
          onChange={handleFileChange}
          className="sr-only"
          id={FILE_BROWSE_INPUT_ID}
        />
        <p className="text-muted-foreground">
          {isDragOver ? 'Release to drop files' : 'Drag and drop a file here'}
        </p>
        <label
          htmlFor={FILE_BROWSE_INPUT_ID}
          className="bg-primary text-primary-foreground hover:bg-primary/90 focus-within:ring-ring mt-3 inline-flex h-9 cursor-pointer items-center justify-center rounded-md px-4 text-sm font-medium shadow-xs transition-colors focus-within:ring-2 focus-within:ring-offset-2"
        >
          Browse for files
        </label>
      </div>

      {selectedFiles.length > 0 && (
        <div className="mt-6">
          <h3 className="text-lg font-medium text-foreground mb-2">Selected Files:</h3>
          <ul className="space-y-2">
            {selectedFiles.map((file) => (
              <li
                key={`${file.name}-${file.size}-${file.lastModified}`}
                className="flex justify-between items-center p-3 bg-muted rounded-md shadow-sm"
              >
                <div>
                  <p className="text-sm font-medium text-foreground">{file.name}</p>
                  <p className="text-xs text-muted-foreground">
                    {(file.size / 1024).toFixed(2)} KB - {file.type}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => removeFile(file.name)}
                  className="text-destructive hover:text-destructive/80 font-semibold text-sm transition-colors"
                  aria-label={`Remove ${file.name}`}
                >
                  Remove
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {selectedFiles.length > 0 && !isUploading && (
        <div className="mt-6 space-y-4">
          <div>
            <label
              htmlFor="file-kind-select"
              className="block text-sm font-medium text-foreground mb-1"
            >
              File Kind
            </label>
            <select
              id="file-kind-select"
              value={fileKind}
              onChange={(e) => setFileKind(e.target.value as FileKind)}
              className="w-full px-3 py-2 bg-background border border-input rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-primary"
            >
              {FILE_KINDS.map((kind) => (
                <option key={kind.value} value={kind.value}>
                  {kind.label}
                </option>
              ))}
            </select>
            <p className="mt-1 text-xs text-muted-foreground">
              Choose how this file is ingested: continuous time-series or offline assay results
            </p>
          </div>
          <div>
            <label
              htmlFor="timezone-select"
              className="block text-sm font-medium text-foreground mb-1"
            >
              Data Timezone
            </label>
            <select
              id="timezone-select"
              value={selectedTimezone}
              onChange={(e) => setSelectedTimezone(e.target.value)}
              disabled={timezoneStatus === 'loading'}
              aria-describedby={
                timezoneStatus === 'error' ? 'timezone-help timezone-status' : 'timezone-help'
              }
              className="w-full px-3 py-2 bg-background border border-input rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-primary"
            >
              {!selectedTimezone && (
                <option value="" disabled>
                  Select a timezone
                </option>
              )}
              {COMMON_TIMEZONES.map((tz) => (
                <option key={tz.value} value={tz.value}>
                  {tz.label}
                </option>
              ))}
            </select>
            <p id="timezone-help" className="mt-1 text-xs text-muted-foreground">
              {timezoneStatus === 'loading'
                ? 'Loading the workspace default timezone...'
                : 'Select the timezone for datetime values in your data'}
            </p>
            {timezoneStatus === 'error' && (
              <Alert
                id="timezone-status"
                variant="warning"
                // assertive: this fires mid-form, and the select it describes cannot be used correctly until read.
                role="alert"
                className="mt-2 px-3 py-2 text-xs"
              >
                <AlertDescription className="block text-xs">
                  {selectedTimezone
                    ? `The workspace default could not be loaded. Using your explicit selection: ${selectedTimezone}.`
                    : 'The workspace default timezone could not be loaded. Choose a timezone before uploading; UTC will only be used if you select it.'}
                </AlertDescription>
              </Alert>
            )}
          </div>
          <div className="text-center">
            <button
              type="button"
              onClick={handleUpload}
              className="bg-primary hover:bg-primary/90 text-primary-foreground font-bold py-3 px-6 rounded-lg shadow-md transition-all duration-150 ease-in-out transform hover:scale-105 disabled:opacity-50 disabled:cursor-not-allowed"
              disabled={
                isUploading ||
                selectedFiles.length === 0 ||
                timezoneStatus === 'loading' ||
                !selectedTimezone
              }
            >
              Upload
            </button>
          </div>
        </div>
      )}

      {isUploading && (
        <div className="mt-6">
          <p className="text-sm font-medium text-foreground mb-1">Uploading...</p>
          <div className="w-full bg-muted rounded-full h-4 overflow-hidden">
            <div
              className="bg-primary h-4 rounded-full transition-all duration-300 ease-in-out"
              style={{ width: `${uploadProgress}%` }}
            ></div>
          </div>
          <p className="text-xs text-muted-foreground text-right mt-1">{uploadProgress}%</p>
        </div>
      )}

      {isProcessing && pollError !== null && (
        <div className="mt-4">
          <StatusUnavailable error={pollError} retry={() => pollNowRef.current()} />
        </div>
      )}

      {isProcessing && acceptedUpload && (
        <Alert variant="info" className="mt-4 p-4">
          <AlertTitle className="mb-2">
            {jobDetail?.status === 'running' ? 'Processing upload' : 'Upload queued'}
          </AlertTitle>
          <AlertDescription className="block">
            <p>
              {acceptedUpload.filename} is safely stored. You can leave this page; its durable
              progress remains in Recent uploads and the Data Library.
            </p>
            <div className="mt-3 h-1.5 w-full overflow-hidden rounded-full bg-info/15">
              <div className="h-full w-1/3 animate-pulse rounded-full bg-info" />
            </div>
            <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
              <dt className="text-current/75">State</dt>
              <dd className="font-medium capitalize">
                {jobDetail?.status ?? acceptedUpload.status}
              </dd>
              <dt className="text-current/75">Current step</dt>
              <dd>{jobDetail?.current_step?.replaceAll('_', ' ') ?? 'Waiting for a worker'}</dd>
              <dt className="text-current/75">Job</dt>
              <dd className="truncate font-mono">{acceptedUpload.job_id}</dd>
            </dl>
          </AlertDescription>
        </Alert>
      )}

      {isTerminalFailure && acceptedUpload && jobDetail && (
        <Alert variant="error" className="mt-4 p-4">
          <AlertTitle className="mb-2">Ingestion could not be completed</AlertTitle>
          <AlertDescription className="block">
            <p>
              {jobDetail.safe_error_message ??
                'The upload is still stored, but its data could not be processed.'}
            </p>
            <div className="mt-3 flex flex-wrap items-center gap-3">
              {jobDetail.retry_allowed && (
                <button
                  type="button"
                  onClick={() => void retryJob()}
                  disabled={isRetrying}
                  className="rounded-md border border-current/35 px-3 py-1.5 text-sm font-medium hover:bg-error/10 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {isRetrying ? 'Queuing retry…' : 'Retry ingestion'}
                </button>
              )}
              <Link href="/data-library" className="font-medium underline underline-offset-4">
                Open Data Library
              </Link>
            </div>
          </AlertDescription>
        </Alert>
      )}

      {backendResponse && (
        <Alert variant="success" className="mt-4 p-4">
          <AlertTitle className="mb-2">
            {backendResponse.is_duplicate ? 'Duplicate upload recognized' : 'Ingestion complete'}
          </AlertTitle>
          <AlertDescription className="block text-xs">
            {backendResponse.is_duplicate ? (
              <p>
                This file already exists in run{' '}
                <span className="font-mono">{backendResponse.run_id}</span>. No new rows were added.
              </p>
            ) : (
              <div className="space-y-2">
                <div className="flex justify-between">
                  <span className="text-current/80">Rows Processed:</span>
                  <span className="font-mono">{backendResponse.rows_processed}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-current/80">Columns Detected:</span>
                  <span className="font-mono">{backendResponse.columns_detected.length}</span>
                </div>
                <div className="mt-3">
                  <span className="text-current/80">Time Ranges:</span>
                  <div className="mt-1 max-h-24 overflow-y-auto">
                    {Object.entries(backendResponse.time_ranges)
                      .slice(0, 5)
                      .map(([variable, range]) => (
                        <div key={variable} className="flex justify-between text-xs">
                          <span className="text-current/80 truncate max-w-[120px]">
                            {variable}:
                          </span>
                          <span className="font-mono">{formatTimeRange(range)}</span>
                        </div>
                      ))}
                    {Object.keys(backendResponse.time_ranges).length > 5 && (
                      <div className="text-xs text-current/80 italic">
                        ...and {Object.keys(backendResponse.time_ranges).length - 5} more variables
                      </div>
                    )}
                  </div>
                </div>
              </div>
            )}
            <div className="mt-3">
              <Link href={`/runs/${backendResponse.run_id}`} className="font-medium underline">
                View run
              </Link>
            </div>
            {backendResponse.resolution_status && (
              <ResolutionStatusDisplay status={backendResponse.resolution_status} />
            )}
          </AlertDescription>
        </Alert>
      )}

      {uploadMessage && (
        <Alert variant={isSuccess ? 'success' : 'error'} className="mt-4 p-3">
          <AlertDescription className="block text-center">{uploadMessage}</AlertDescription>
        </Alert>
      )}
    </div>
  );
}

interface ResolutionStatusDisplayProps {
  status: NonNullable<FileUploadResponse['resolution_status']>;
}

function ResolutionStatusDisplay({
  status,
}: ResolutionStatusDisplayProps): React.ReactElement | null {
  const hasAutoCreated = status.auto_created.length > 0;
  const hasAmbiguous = Object.keys(status.ambiguous).length > 0;
  const hasFallback = status.fallback.length > 0;
  const unresolved = status.unresolved ?? [];
  const hasUnresolved = unresolved.length > 0;

  if (!hasAutoCreated && !hasAmbiguous && !hasFallback && !hasUnresolved) {
    return null;
  }

  return (
    <div className="mt-4 border-t border-current/25 pt-3 text-xs">
      <div className="font-medium mb-2">Metric Resolution</div>
      {hasAutoCreated && (
        <div className="mb-2">
          <span className="font-medium">Auto-created:</span> {status.auto_created.join(', ')}
        </div>
      )}
      {hasAmbiguous && (
        <div className="mb-2">
          <div className="font-medium">Ambiguous:</div>
          <ul className="mt-1 space-y-1">
            {Object.entries(status.ambiguous).map(([column, data]) => (
              <li key={column}>
                {column} &rarr; {data.selected}
                {data.candidates.length > 1 && (
                  <span className="text-current/80">
                    {' '}
                    (candidates: {data.candidates.join(', ')})
                  </span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
      {hasFallback && (
        <div>
          <span className="font-medium">Fallback:</span> {status.fallback.join(', ')}
        </div>
      )}
      {hasUnresolved && (
        <div>
          <span className="font-medium">Needs mapping:</span> {unresolved.join(', ')}
        </div>
      )}
    </div>
  );
}
