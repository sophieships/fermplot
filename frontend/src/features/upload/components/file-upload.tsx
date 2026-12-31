import type React from 'react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { StatusUnavailable } from '@/components/status-unavailable';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { apiClient } from '@/lib/api/client';
import type { BoundUploadDestination, FileUploadResponse } from '@/lib/api/endpoints/upload';
import { classifyPlainUpload, type FileUploadOutcome } from '@/lib/api/upload-outcome';
import { dynamic } from '@/lib/dynamic';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import { formatFileSize } from '@/lib/format-number';
import { removeSession } from '@/lib/storage';
import { useCurrentUser } from '@/providers/auth-provider';
import { reviewSlot, savedReview } from '../hooks/source-review';
import {
  type DestinationAccess,
  useDestinationUploadSection,
} from '../hooks/use-destination-upload-section';
import { usePlainUpload } from '../hooks/use-plain-upload';
import { isAssayReader, useReadChoices } from '../hooks/use-read-choices';
import { useStageFiles } from '../hooks/use-stage-files';
import { type QueuedUpload, useUploadIngestion } from '../hooks/use-upload-ingestion';
import { fileIdentity } from '../lib/upload-destination';
import { AmbrStationOptions } from './ambr-station-options';
import { AssayReaderMap } from './assay-reader-map';
import { DestinationBoundAlert } from './destination-outcome';
import { DestinationUploadSection } from './destination-upload-section';
import { FileDropZone } from './file-drop-zone';
import {
  PlainUploadTracker,
  ResolutionStatusDisplay,
  UploadCompleteAlert,
} from './plain-upload-outcome';
import { StageFiles } from './stage-files';
import type { DestinationSelection } from './upload-destination-picker';
import {
  DestinationUnconfirmedAlert,
  UploadIngestionFailureAlert,
  UploadQueuedAlert,
} from './upload-ingestion-outcome';
import { type TimezoneStatus, UploadReadOptions } from './upload-read-options';

export type { DestinationAccess } from '../hooks/use-destination-upload-section';

const LayoutReview = dynamic(() => import('./layout-review').then((m) => m.LayoutReview), {
  loading: () => <Skeleton className="h-40 w-full" />,
});
const SpecifiedSchemaReview = dynamic(
  () => import('./specified-schema-review').then((module) => module.SpecifiedSchemaReview),
  { loading: () => <Skeleton className="h-40 w-full" /> }
);

const REVIEW_UNIT_REASON =
  'A reviewed layout uploads as a new run on its own, not into a planned unit.';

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

type PlainUploadEntry = { key: string; scope: string } & (
  | { upload: QueuedUpload }
  | { response: FileUploadResponse }
  | { unavailable: true }
);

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
  const user = useCurrentUser();
  const [saved, setResume] = useState(() => ({
    scope: user.scopeKey,
    review: savedReview(user.scopeKey),
  }));
  const resume = saved.scope === user.scopeKey ? saved.review : undefined;
  const clearReview = () => {
    removeSession(reviewSlot(user.scopeKey));
    setResume({ scope: user.scopeKey, review: undefined });
  };
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadMessage, setUploadMessage] = useState<string | null>(null);
  const [selectedTimezone, setSelectedTimezone] = useState<string>('UTC');
  const [timezoneStatus, setTimezoneStatus] = useState<TimezoneStatus>('loading');
  const [timezoneError, setTimezoneError] = useState<unknown>(null);
  const [timezoneAttempt, setTimezoneAttempt] = useState(0);
  const [plainUploads, setPlainUploads] = useState<PlainUploadEntry[]>([]);
  const plainUpload = usePlainUpload();
  const staging = useStageFiles();
  const dismissUploadFailure = plainUpload.dismiss;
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
    jobDetail,
    boundDestination,
    pollError,
    isRetrying,
    retryJob,
    isTerminalFailure,
    isBoundOutcome,
    isProcessing,
    statusRead,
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

    apiClient
      .get<{ timezone: string }>('/settings/timezone/default')
      .then((data) => {
        const timezone = data.timezone?.trim();
        if (!timezone) throw new Error('Default timezone response was empty');
        if (cancelled) return;
        // A retry keeps a timezone the user chose while the default was unavailable.
        setSelectedTimezone((current) => (timezoneAttempt > 0 && current ? current : timezone));
        setTimezoneStatus('ready');
      })
      .catch((error: unknown) => {
        logError(error, { operation: 'fetchDefaultTimezone' });
        if (cancelled) return;
        // UTC is not a safe implicit fallback: clearing the field makes the user choose before upload.
        if (timezoneAttempt === 0) setSelectedTimezone('');
        setTimezoneError(error);
        setTimezoneStatus('error');
      });

    return () => {
      cancelled = true;
    };
  }, [timezoneAttempt]);

  const retryTimezone = useCallback(() => {
    setTimezoneStatus('loading');
    setTimezoneAttempt((attempt) => attempt + 1);
  }, []);

  const firstFile = selectedFiles[0] ?? null;
  const { choices: readChoices, readAs, setReadAs, inferring } = useReadChoices(firstFile);

  const layoutFile = firstFile
    ? readAs === 'layout'
      ? firstFile
      : null
    : resume && 'choice' in resume
      ? resume
      : null;
  const schema = firstFile
    ? readAs === 'specified_schema'
      ? firstFile
      : null
    : resume && 'corrections' in resume
      ? resume
      : null;
  const layoutTimezone = resume?.timezone ?? selectedTimezone;

  function addFiles(files: File[]): void {
    clearReview();
    setSelectedFiles((prev) => [...prev, ...files]);
    setUploadMessage(null);
    dismissUploadFailure();
  }

  async function sendPlain(name: string, send: () => Promise<FileUploadOutcome | null>) {
    setIsUploading(true);
    setUploadProgress(0);
    setUploadMessage(null);

    const data = await send();
    setIsUploading(false);
    setUploadProgress(100);
    if (data === null) {
      onUploadComplete?.(false, name);
      return;
    }
    clearReview();
    setSelectedFiles([]);
    const result = classifyPlainUpload(data);
    if (result.kind === 'file') {
      const { response } = result;
      setPlainUploads((prev) => [
        ...prev,
        { key: response.data_source_id, scope: scopeKey, response },
      ]);
      onUploadCompleteRef.current?.(true, response.filename);
    } else if (result.kind === 'job') {
      const { receipt } = result;
      const upload: QueuedUpload = {
        job_id: receipt.job_id,
        filename: receipt.filename,
        status: receipt.status,
        run: receipt,
        destination: null,
        place: null,
      };
      setPlainUploads((prev) => [...prev, { key: receipt.job_id, scope: scopeKey, upload }]);
      onUploadQueuedRef.current?.(receipt.filename);
    } else {
      setPlainUploads((prev) => [
        ...prev,
        { key: `unavailable-${data.data_source_id}`, scope: scopeKey, unavailable: true },
      ]);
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
    if (readAs !== 'timeseries' && readAs !== 'assay') {
      setUploadMessage('Choose how to read the file before uploading.');
      return;
    }
    const [file] = selectedFiles;
    if (destinationActive) {
      await uploadToDestination(file, readAs);
      return;
    }
    await sendPlain(file.name, () => plainUpload.upload(file, readAs, selectedTimezone));
  }

  function removeFile(fileName: string): void {
    if (destinationLocked) return;
    clearReview();
    setSelectedFiles((prev) => prev.filter((file) => file.name !== fileName));
  }

  const isSuccess = boundDestination !== null;

  return (
    <div className="rounded-lg border bg-card p-6 shadow-sm">
      <FileDropZone readOnlyReason={readOnlyReason} onFiles={addFiles} />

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
          {selectedFiles.length > 1 && readOnlyReason === null && (
            <StageFiles files={selectedFiles} staging={staging} />
          )}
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
          <UploadReadOptions
            choices={readChoices}
            readAs={readAs}
            onReadAsChange={setReadAs}
            inferring={inferring}
            locked={destinationLocked}
            timezone={selectedTimezone}
            onTimezoneChange={setSelectedTimezone}
            timezoneStatus={timezoneStatus}
            timezoneError={timezoneError}
            onTimezoneRetry={retryTimezone}
          />
          {(!readAs || readAs === 'timeseries' || readAs === 'assay') && (
            <div className="text-center">
              <Button
                type="button"
                size="lg"
                onClick={() => {
                  handleUpload().catch((failure: unknown) => {
                    setIsUploading(false);
                    setUploadMessage(getApiErrorMessage(failure));
                  });
                }}
                disabled={
                  isUploading ||
                  destinationUpload.busy ||
                  selectedFiles.length === 0 ||
                  timezoneStatus === 'loading' ||
                  !selectedTimezone ||
                  !readAs ||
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
          )}
        </div>
      )}

      {firstFile && readAs === 'ambr250_station' && (
        <AmbrStationOptions
          key={`${scopeKey}:${fileIdentity(firstFile)}`}
          file={firstFile}
          timezone={selectedTimezone}
          timezoneStatus={timezoneStatus}
          onTimezoneChange={setSelectedTimezone}
          busy={isUploading}
          blocked={destinationActive}
          onUpload={(stagedId, options) =>
            void sendPlain(firstFile.name, () =>
              plainUpload.uploadStaged(firstFile, stagedId, 'ambr250_station', selectedTimezone, {
                ambr_options: options,
              })
            )
          }
        />
      )}

      {firstFile && isAssayReader(readAs) && (
        <AssayReaderMap
          key={`${scopeKey}:${fileIdentity(firstFile)}`}
          file={firstFile}
          reader={readAs}
          ready={timezoneStatus !== 'loading' && !!selectedTimezone}
          busy={isUploading}
          blocked={destinationActive}
          onUpload={(stagedId, fields) =>
            void sendPlain(firstFile.name, () =>
              plainUpload.uploadStaged(firstFile, stagedId, 'assay', selectedTimezone, fields)
            )
          }
        />
      )}

      {resume && !readOnlyReason && (
        <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
          <h3 className="break-all font-medium">
            {resume.name} · {resume.timezone}
          </h3>
          <Button type="button" variant="outline" onClick={clearReview}>
            Dismiss review
          </Button>
        </div>
      )}
      {schema && readOnlyReason === null && (
        <SpecifiedSchemaReview
          key={firstFile ? fileIdentity(firstFile) : resume?.stagedId}
          file={schema}
          timezone={resume?.timezone ?? (timezoneStatus === 'loading' ? '' : selectedTimezone)}
          busy={isUploading}
          blockedReason={
            selectedFiles.length > 1
              ? 'Select one file for a specified schema.'
              : destinationActive
                ? 'Choose “A new run on its own” to upload with a specified schema.'
                : null
          }
          resetConflict={plainUpload.previewConflict ? dismissUploadFailure : null}
          onUpload={(stagedId, options) =>
            void sendPlain(schema.name, () =>
              plainUpload.uploadStaged(schema, stagedId, 'timeseries', layoutTimezone, {
                specified_schema: options,
              })
            )
          }
        />
      )}

      {layoutFile && !readOnlyReason && (
        <LayoutReview
          key={firstFile ? `${scopeKey}:${fileIdentity(firstFile)}` : resume?.stagedId}
          file={layoutFile}
          timezone={layoutTimezone}
          busy={isUploading}
          blockedReason={destinationActive ? REVIEW_UNIT_REASON : null}
          onUpload={(stagedId, revisionId, fileKind) =>
            void sendPlain(layoutFile.name, () =>
              plainUpload.promote(layoutFile, stagedId, revisionId, fileKind, layoutTimezone)
            )
          }
        />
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
          <StatusUnavailable {...statusRead} />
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

      {plainUploads
        .filter((entry) => entry.scope === scopeKey)
        .map((entry) =>
          'response' in entry ? (
            <UploadCompleteAlert
              key={entry.key}
              response={entry.response}
              profile={entry.response.source_profile}
            />
          ) : 'upload' in entry ? (
            <PlainUploadTracker
              key={entry.key}
              scopeKey={scopeKey}
              upload={entry.upload}
              onUploadComplete={onUploadComplete}
              onStatusUnavailableChange={onStatusUnavailableChange}
              setUploadMessage={setUploadMessage}
            />
          ) : (
            <Alert key={entry.key} variant="warning" role="status">
              <AlertDescription>Upload status unavailable</AlertDescription>
            </Alert>
          )
        )}

      {(uploadMessage ?? plainUpload.error) && (
        <Alert variant={isSuccess ? 'success' : 'error'} size="sm" className="mt-4">
          <AlertDescription className="block text-center">
            {uploadMessage ?? plainUpload.error}
          </AlertDescription>
        </Alert>
      )}
    </div>
  );
}
