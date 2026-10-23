'use client';

import Link from 'next/link';
import type React from 'react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { apiClient } from '@/lib/api';
import { uploadAPI } from '@/lib/api/endpoints/upload';
import { isAPIError } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import { formatFileSize } from '@/lib/format-number';
import {
  type FileKind,
  type FileUploadOutcome,
  FileUploadOutcomeSchema,
  type FileUploadResponse,
} from '@/lib/validation/file-upload.schema';
import type { BoundUploadDestination } from '@/lib/validation/upload-destination.schema';
import { REJECTION_MESSAGES } from '../lib/upload-destination';
import { useUploadIngestion } from '../hooks/use-upload-ingestion';
import { DestinationBoundAlert } from './destination-outcome';
import {
  UploadQueuedAlert,
  UploadIngestionFailureAlert,
  DestinationUnconfirmedAlert,
} from './upload-ingestion-outcome';
import { StatusUnavailable } from './status-unavailable';
import type { DestinationSelection } from './upload-destination-picker';
import { DestinationUploadSection } from './destination-upload-section';
import {
  useDestinationUploadSection,
  type DestinationAccess,
} from '../hooks/use-destination-upload-section';
export type { DestinationAccess } from '../hooks/use-destination-upload-section';

/** Exported: the page header's "Upload files" action is a `<label>` for this input. */
export const FILE_BROWSE_INPUT_ID = 'file-browse-input';

const FILE_KINDS: { value: FileKind; label: string }[] = [
  { value: 'timeseries', label: 'Time-series measurements' },
  { value: 'assay', label: 'Sample and assay results' },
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
  destinationAccess?: DestinationAccess;
  initialDestination?: DestinationSelection | null;
  onDestinationBound?: (destination: BoundUploadDestination) => void;
  /** Set when the caller's workspace role cannot upload; every file control is disabled. */
  readOnlyReason?: string | null;
}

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
  destinationAccess,
  initialDestination = null,
  onDestinationBound,
  readOnlyReason = null,
}: FileUploadProps): React.ReactElement {
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadMessage, setUploadMessage] = useState<string | null>(null);
  const [isDragOver, setIsDragOver] = useState(false);
  const [selectedTimezone, setSelectedTimezone] = useState<string>('UTC');
  const [timezoneStatus, setTimezoneStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  // Null until the header identifies a kind or the person picks one: the kind picks the parser.
  const [fileKind, setFileKind] = useState<FileKind | null>(null);
  const [fileKindInferring, setFileKindInferring] = useState(false);
  const onUploadCompleteRef = useRef(onUploadComplete);
  const onUploadQueuedRef = useRef(onUploadQueued);
  onUploadCompleteRef.current = onUploadComplete;
  onUploadQueuedRef.current = onUploadQueued;

  const ingestion = useUploadIngestion({
    scopeKey,
    onUploadComplete,
    onStatusUnavailableChange,
    setUploadMessage,
    onDestinationBound: (bound) => {
      onDestinationBound?.(bound);
      // The unit is filled now; the next upload needs a fresh choice.
      destinationState.clearUnit();
    },
  });
  const {
    acceptedUpload,
    setAcceptedUpload,
    jobDetail,
    setJobDetail,
    boundDestination,
    backendResponse,
    setBackendResponse,
    pollError,
    setPollError,
    acceptedScope,
    isRetrying,
    retryJob,
    isTerminalFailure,
    isBoundOutcome,
    isProcessing,
    pollNow,
  } = ingestion;
  const destinationState = useDestinationUploadSection({
    scopeKey,
    destinationAccess,
    initialDestination,
    selectedTimezone,
    ingestion,
    setSelectedFiles,
    setUploadMessage,
    onUploadQueued,
  });
  const {
    destinationActive,
    destinationLocked,
    destinationReady,
    destinationUpload,
    uploadToDestination,
  } = destinationState;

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

  const firstFile = selectedFiles[0] ?? null;
  useEffect(() => {
    setFileKind(null);
    if (!firstFile) return;
    const controller = new AbortController();
    setFileKindInferring(true);
    uploadAPI
      .inferFileKind(firstFile, { signal: controller.signal })
      .then((inference) => setFileKind((chosen) => chosen ?? inference.file_kind))
      .catch((error: unknown) => {
        if (!controller.signal.aborted) logError(error, { operation: 'inferFileKind' });
      })
      .finally(() => {
        if (!controller.signal.aborted) setFileKindInferring(false);
      });
    return () => controller.abort();
  }, [firstFile]);

  function handleFileChange(event: React.ChangeEvent<HTMLInputElement>): void {
    if (!event.target.files) return;
    const files = Array.from(event.target.files);
    setSelectedFiles((prev) => [...prev, ...files]);
    setUploadMessage(null);
  }

  const handleDrop = useCallback(
    (event: React.DragEvent<HTMLDivElement>) => {
      event.preventDefault();
      event.stopPropagation();
      setIsDragOver(false);
      if (readOnlyReason !== null || !event.dataTransfer.files) return;
      const files = Array.from(event.dataTransfer.files);
      setSelectedFiles((prev) => [...prev, ...files]);
      setUploadMessage(null);
    },
    [readOnlyReason]
  );

  const handleDragOver = useCallback(
    (event: React.DragEvent<HTMLDivElement>) => {
      event.preventDefault();
      event.stopPropagation();
      if (readOnlyReason === null) setIsDragOver(true);
    },
    [readOnlyReason]
  );

  const handleDragLeave = useCallback((event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    setIsDragOver(false);
  }, []);

  async function uploadFile(file: File, fileKind: FileKind): Promise<void> {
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
        setAcceptedUpload({
          job_id: data.job_id,
          filename: data.filename,
          status: data.status,
          run: data,
          destination: null,
          place: null,
        });
        setJobDetail(null);
        setUploadMessage(null);
        onUploadQueuedRef.current?.(data.filename);
      }
    } catch (error: unknown) {
      logError(error, { operation: 'uploadFile', fileName: file.name });
      const code = isAPIError(error) && error.status >= 400 && error.status < 500
        ? problemCode(error.body) : null;
      const message = code && Object.hasOwn(REJECTION_MESSAGES, code)
        ? REJECTION_MESSAGES[code] : getApiErrorMessage(error);
      setUploadMessage(`Failed to upload ${file.name}: ${message}`);
      onUploadComplete?.(false, file.name);
    } finally {
      setIsUploading(false);
      setUploadProgress(100);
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
    if (!fileKind) {
      setUploadMessage('Choose how to read the file before uploading.');
      return;
    }
    if (destinationActive) {
      await uploadToDestination(selectedFiles[0], fileKind);
      return;
    }
    await uploadFile(selectedFiles[0], fileKind);
  }

  function removeFile(fileName: string): void {
    if (destinationLocked) return;
    setSelectedFiles((prev) => prev.filter((file) => file.name !== fileName));
  }

  const isSuccess = backendResponse !== null || boundDestination !== null;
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
          disabled={readOnlyReason !== null}
          className="sr-only"
          id={FILE_BROWSE_INPUT_ID}
        />
        {readOnlyReason !== null ? (
          <>
            <Button type="button" disabled>
              Browse for files
            </Button>
            <p className="text-muted-foreground mt-3 text-sm">{readOnlyReason}</p>
          </>
        ) : (
          <>
            <p className="text-muted-foreground">
              {isDragOver ? 'Release to drop files' : 'Drag and drop a file here'}
            </p>
            <label
              htmlFor={FILE_BROWSE_INPUT_ID}
              className="bg-primary text-primary-foreground hover:bg-primary/90 focus-within:ring-ring mt-3 inline-flex h-9 cursor-pointer items-center justify-center rounded-md px-4 text-sm font-medium shadow-xs transition-colors focus-within:ring-2 focus-within:ring-offset-2"
            >
              Browse for files
            </label>
          </>
        )}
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
                    {formatFileSize(file.size)} - {file.type}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => removeFile(file.name)}
                  disabled={destinationLocked}
                  className="text-destructive hover:text-destructive/80 font-semibold text-sm transition-colors disabled:opacity-50"
                  aria-label={`Remove ${file.name}`}
                >
                  Remove
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      <DestinationUploadSection
        destinationState={destinationState}
        destinationAccess={destinationAccess}
        isUploading={isUploading}
        setUploadMessage={setUploadMessage}
      />

      {selectedFiles.length > 0 && !isUploading && (
        <div className="mt-6 space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            <div>
              <label
                htmlFor="file-kind-select"
                className="block text-sm font-medium text-foreground mb-1"
              >
                Read file as
              </label>
              <select
                id="file-kind-select"
                value={fileKind ?? ''}
                disabled={destinationLocked}
                onChange={(e) => setFileKind(e.target.value as FileKind)}
                className="w-full px-3 py-2 bg-background border border-input rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-primary"
              >
                {!fileKind && (
                  <option value="" disabled>
                    {fileKindInferring ? 'Reading the header…' : 'Choose how to read this file'}
                  </option>
                )}
                {FILE_KINDS.map((kind) => (
                  <option key={kind.value} value={kind.value}>
                    {kind.label}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label
                htmlFor="timezone-select"
                className="block text-sm font-medium text-foreground mb-1"
              >
                Data timezone
              </label>
              <select
                id="timezone-select"
                value={selectedTimezone}
                onChange={(e) => setSelectedTimezone(e.target.value)}
                disabled={timezoneStatus === 'loading' || destinationLocked}
                aria-describedby={
                  timezoneStatus === 'loading'
                    ? 'timezone-help'
                    : timezoneStatus === 'error'
                      ? 'timezone-status'
                      : undefined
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
              {timezoneStatus === 'loading' && (
                <p id="timezone-help" className="mt-1 text-xs text-muted-foreground">
                  Loading the workspace default timezone...
                </p>
              )}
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
          </div>
          <div className="text-center">
            <Button
              type="button"
              size="lg"
              onClick={handleUpload}
              disabled={
                isUploading ||
                destinationUpload.busy ||
                selectedFiles.length === 0 ||
                timezoneStatus === 'loading' ||
                !selectedTimezone ||
                !fileKind ||
                (destinationActive && (!destinationReady || destinationUpload.pending !== null))
              }
            >
              {destinationUpload.busy
                ? 'Uploading…'
                : destinationActive
                  ? 'Upload into planned unit'
                  : 'Upload'}
            </Button>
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
          <StatusUnavailable error={pollError} retry={pollNow} />
        </div>
      )}

      {isProcessing && acceptedUpload && (
        <UploadQueuedAlert acceptedUpload={acceptedUpload} jobDetail={jobDetail} />
      )}

      {isTerminalFailure && acceptedUpload && jobDetail && (
        <UploadIngestionFailureAlert
          acceptedUpload={acceptedUpload}
          jobDetail={jobDetail}
          isRetrying={isRetrying}
          retryJob={retryJob}
        />
      )}

      {isBoundOutcome && acceptedUpload && jobDetail && !boundDestination && (
        <DestinationUnconfirmedAlert acceptedUpload={acceptedUpload} jobDetail={jobDetail} />
      )}

      {boundDestination && jobDetail && (
        <DestinationBoundAlert
          job={jobDetail}
          destination={boundDestination}
          studyName={acceptedUpload?.place?.studyName ?? 'its study'}
          unitLabel={acceptedUpload?.place?.unitLabel ?? 'its planned unit'}
        >
          {jobDetail.result && (
            <div className="mt-2 space-y-1">
              <div className="flex justify-between">
                <span className="text-current/80">Rows Processed:</span>
                <span className="font-mono">{jobDetail.result.rows_processed}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-current/80">Columns Detected:</span>
                <span className="font-mono">{jobDetail.result.columns_detected.length}</span>
              </div>
            </div>
          )}
          {jobDetail.result?.resolution_status && (
            <ResolutionStatusDisplay status={jobDetail.result.resolution_status} />
          )}
        </DestinationBoundAlert>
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
      <div className="font-medium mb-2">Metric resolution</div>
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
