'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import type React from 'react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { apiClient } from '@/lib/api';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import {
  type FileKind,
  type FileUploadResponse,
  FileUploadResponseSchema,
} from '@/lib/validation/file-upload.schema';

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
}

// A time range is a plain array on the wire, not a pair — see file-upload.schema.ts for
// why. A malformed one should cost this row of the summary, not blank the success panel
// after an upload that landed.
function formatTimeRange(range: number[]): string {
  if (range.length < 2) {
    return 'unavailable';
  }
  return `${range[0].toFixed(1)}h - ${range[1].toFixed(1)}h`;
}

export default function FileUpload({ onUploadComplete }: FileUploadProps): React.ReactElement {
  const router = useRouter();
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadMessage, setUploadMessage] = useState<string | null>(null);
  const [isDragOver, setIsDragOver] = useState(false);
  const [backendResponse, setBackendResponse] = useState<FileUploadResponse | null>(null);
  const [selectedTimezone, setSelectedTimezone] = useState<string>('UTC');
  const [timezoneStatus, setTimezoneStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [fileKind, setFileKind] = useState<FileKind>('timeseries');
  const redirectTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // The success panel offers a "View run" link, so the user can leave inside the
  // redirect delay. A surviving timer would then yank them back off wherever they went.
  useEffect(
    () => () => {
      if (redirectTimer.current) clearTimeout(redirectTimer.current);
    },
    []
  );

  // Fetch default timezone from server settings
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
        // UTC is a valid choice, but it is not a safe implicit fallback. Clearing the
        // field makes the user choose it (or another timezone) before upload can proceed.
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
    // A redirect armed by an earlier upload would fire mid-flight and navigate away
    // from this one's outcome — its error message included.
    if (redirectTimer.current) {
      clearTimeout(redirectTimer.current);
      redirectTimer.current = null;
    }

    try {
      const data = await apiClient.upload<FileUploadResponse>('/upload', formData, {
        schema: FileUploadResponseSchema,
      });
      setBackendResponse(data);
      setUploadMessage(
        data.is_duplicate
          ? `${data.filename} was recognized as a duplicate of existing data in run ${data.run_id}. No new rows were added.`
          : `Successfully uploaded ${data.filename} - ${data.rows_processed} rows processed, ${data.columns_detected.length} columns detected`
      );
      setSelectedFiles([]);
      onUploadComplete?.(true, data.filename);

      redirectTimer.current = setTimeout(() => {
        router.push(`/runs/${data.run_id}`);
      }, 2000);
    } catch (error: unknown) {
      logError(error, { operation: 'uploadFile', fileName: file.name });
      setUploadMessage(`Failed to upload ${file.name}: ${getApiErrorMessage(error)}`);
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
    await uploadFile(selectedFiles[0]);
  }

  function removeFile(fileName: string): void {
    setSelectedFiles((prev) => prev.filter((file) => file.name !== fileName));
  }

  const isSuccess = backendResponse !== null;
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
        {/* sr-only, not hidden: `display: none` takes the input out of the tab order, so
            the label that used to be the only affordance had no keyboard path behind it. */}
        <input
          type="file"
          multiple
          onChange={handleFileChange}
          className="sr-only"
          id="file-browse-input"
        />
        <p className="text-muted-foreground">
          {isDragOver ? 'Release to drop files' : 'Drag and drop a file here'}
        </p>
        {/* A real button, not a line of blue text: the only affordance on the page was
            styled as prose and read as a caption. */}
        <label
          htmlFor="file-browse-input"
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
              <p
                id="timezone-status"
                role="alert"
                className="mt-2 rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-700 dark:bg-amber-950/30 dark:text-amber-200"
              >
                {selectedTimezone
                  ? `The workspace default could not be loaded. Using your explicit selection: ${selectedTimezone}.`
                  : 'The workspace default timezone could not be loaded. Choose a timezone before uploading; UTC will only be used if you select it.'}
              </p>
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

      {backendResponse && (
        <div className="mt-4 p-4 bg-green-50 dark:bg-green-900/20 border border-green-200 dark:border-green-800 rounded-md">
          <h4 className="text-sm font-medium text-green-800 dark:text-green-300 mb-2">
            {backendResponse.is_duplicate
              ? 'Duplicate upload recognized'
              : 'Upload Analysis Complete'}
          </h4>
          {backendResponse.is_duplicate ? (
            <p className="text-xs text-green-700 dark:text-green-400">
              This file already exists in run{' '}
              <span className="font-mono text-green-800 dark:text-green-300">
                {backendResponse.run_id}
              </span>
              . No new rows were added.
            </p>
          ) : (
            <div className="space-y-2 text-xs">
              <div className="flex justify-between">
                <span className="text-green-700 dark:text-green-400">Rows Processed:</span>
                <span className="font-mono text-green-800 dark:text-green-300">
                  {backendResponse.rows_processed}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-green-700 dark:text-green-400">Columns Detected:</span>
                <span className="font-mono text-green-800 dark:text-green-300">
                  {backendResponse.columns_detected.length}
                </span>
              </div>
              <div className="mt-3">
                <span className="text-green-700 dark:text-green-400">Time Ranges:</span>
                <div className="mt-1 max-h-24 overflow-y-auto">
                  {Object.entries(backendResponse.time_ranges)
                    .slice(0, 5)
                    .map(([variable, range]) => (
                      <div key={variable} className="flex justify-between text-xs">
                        <span className="text-green-600 dark:text-green-400 truncate max-w-[120px]">
                          {variable}:
                        </span>
                        <span className="font-mono text-green-700 dark:text-green-300">
                          {formatTimeRange(range)}
                        </span>
                      </div>
                    ))}
                  {Object.keys(backendResponse.time_ranges).length > 5 && (
                    <div className="text-xs text-green-600 dark:text-green-400 italic">
                      ...and {Object.keys(backendResponse.time_ranges).length - 5} more variables
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}
          <div className="mt-3 text-xs text-green-600 dark:text-green-400">
            <Link
              href={`/runs/${backendResponse.run_id}`}
              className="font-medium text-green-700 underline dark:text-green-300"
            >
              View run
            </Link>{' '}
            &mdash; opening it automatically in a moment...
          </div>
          {backendResponse.resolution_status && (
            <ResolutionStatusDisplay status={backendResponse.resolution_status} />
          )}
        </div>
      )}

      {uploadMessage && (
        <div
          className={`mt-4 p-3 rounded-md text-sm text-center ${
            isSuccess
              ? 'bg-green-100 dark:bg-green-900/20 text-green-700 dark:text-green-400'
              : 'bg-red-100 dark:bg-red-900/20 text-red-700 dark:text-red-400'
          }`}
        >
          {uploadMessage}
        </div>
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
    <div className="mt-4 border-t border-green-200/60 pt-3 text-xs text-green-700 dark:text-green-300">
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
                  <span className="text-green-600 dark:text-green-400">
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
