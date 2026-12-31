import type React from 'react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { StatusUnavailable } from '@/components/status-unavailable';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import {
  type DropItem,
  ExperimentDrop,
  FolderInbox,
  LastDrop,
  PreviousImport,
} from '@/features/upload-batch';
import { apiClient } from '@/lib/api/client';
import type { BoundUploadDestination, FileUploadResponse } from '@/lib/api/endpoints/upload';
import { classifyPlainUpload, type FileUploadOutcome } from '@/lib/api/upload-outcome';
import { dynamic } from '@/lib/dynamic';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import {
  type DestinationAccess,
  useDestinationUploadSection,
} from '../hooks/use-destination-upload-section';
import { usePlainUpload } from '../hooks/use-plain-upload';
import { isAssayReader, useReadChoices } from '../hooks/use-read-choices';
import type { ReviewFile } from '../hooks/use-staged-file';
import { type QueuedUpload, useUploadIngestion } from '../hooks/use-upload-ingestion';
import { fileIdentity } from '../lib/upload-destination';
import { AmbrStationOptions } from './ambr-station-options';
import { AssayReaderMap } from './assay-reader-map';
import { DestinationBoundAlert } from './destination-outcome';
import { DestinationUploadSection } from './destination-upload-section';
import { FileDropZone, isSystemFile } from './file-drop-zone';
import { LazyLayoutReview } from './lazy-layout-review';
import {
  PlainUploadTracker,
  ResolutionStatusDisplay,
  UploadCompleteAlert,
} from './plain-upload-outcome';
import { SelectedArrival, SelectedFiles, SkippedFiles } from './selected-files';

import type { DestinationSelection } from './upload-destination-picker';
import {
  DestinationUnconfirmedAlert,
  UploadIngestionFailureAlert,
  UploadQueuedAlert,
} from './upload-ingestion-outcome';
import { type TimezoneStatus, UploadReadOptions } from './upload-read-options';

export type { DestinationAccess } from '../hooks/use-destination-upload-section';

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
  /** Disables file controls when the role cannot upload. */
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
  const [batch, setBatch] = useState({ scopeKey, items: [] as DropItem[] });
  const drop = batch.scopeKey === scopeKey ? batch.items : [];
  const skipped = drop.filter(({ path }) => isSystemFile(path));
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

  const [review, setReview] = useState<(Exclude<ReviewFile, File> & { scopeKey: string }) | null>(
    null
  );
  const inbox = review?.scopeKey === scopeKey && !readOnlyReason ? review : null;
  const firstFile = inbox?.inbox.same_file ? null : (inbox ?? selectedFiles[0] ?? null);
  const reviewKey =
    firstFile && ('stagedId' in firstFile ? firstFile.stagedId : fileIdentity(firstFile));
  const {
    choices: readChoices,
    readAs,
    setReadAs,
    inferring,
    suggestion,
  } = useReadChoices(firstFile);

  function addBatch(items: DropItem[]) {
    setBatch({
      scopeKey,
      items: [...drop, ...selectedFiles.map((file) => ({ file, path: file.name })), ...items],
    });
    setSelectedFiles([]);
    setUploadMessage(null);
    dismissUploadFailure();
  }

  function addFiles(files: File[]): void {
    if (selectedFiles.length || drop.length)
      addBatch(files.map((file) => ({ file, path: file.name })));
    else setSelectedFiles(files);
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
    setSelectedFiles([]);
    setReview(null);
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
    if (!firstFile) {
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
    const file = firstFile;
    if ('stagedId' in file) {
      await sendPlain(file.name, () =>
        plainUpload.uploadStaged(file, file.stagedId, readAs, selectedTimezone)
      );
      return;
    }
    if (destinationActive) {
      await uploadToDestination(file, readAs);
      return;
    }
    await sendPlain(file.name, () => plainUpload.upload(file, readAs, selectedTimezone));
  }

  function removeFile(fileName: string): void {
    if (destinationLocked) return;
    setSelectedFiles((prev) => prev.filter((file) => file.name !== fileName));
  }

  const isSuccess = boundDestination !== null;

  return (
    <div className="rounded-lg border bg-card p-6 shadow-sm">
      {inbox ? (
        <>
          <PreviousImport reading={inbox.inbox} />
          <SelectedArrival
            file={inbox}
            busy={isUploading}
            onBack={() => {
              setReview(null);
              dismissUploadFailure();
            }}
          />
        </>
      ) : (
        <FileDropZone readOnlyReason={readOnlyReason} onFiles={addFiles} onBatch={addBatch} />
      )}
      {!readOnlyReason &&
        !firstFile &&
        !inbox &&
        !drop.length &&
        !destinationActive &&
        !destinationLocked &&
        !isUploading && (
          <FolderInbox
            key={'inbox-' + scopeKey}
            // Run replacement starts here after review.
            onReview={(file) => {
              if (!file.inbox) return;
              dismissUploadFailure();
              setUploadMessage(null);
              setReview({
                scopeKey,
                stagedId: file.id,
                name: file.original_name,
                inbox: file.inbox,
              });
            }}
          />
        )}
      {!drop.length && !readOnlyReason && !inbox && <LastDrop key={scopeKey} scopeKey={scopeKey} />}
      {skipped.length > 0 && <SkippedFiles skipped={skipped} />}
      {drop.length > skipped.length && !readOnlyReason && (
        <ExperimentDrop
          key={scopeKey}
          items={drop.filter((item) => !skipped.includes(item))}
          remove={(item) =>
            setBatch((current) => ({
              ...current,
              items: current.items.filter((row) => row !== item),
            }))
          }
        />
      )}

      {selectedFiles.length > 0 && (
        <SelectedFiles
          selectedFiles={selectedFiles}
          destinationLocked={destinationLocked}
          removeFile={removeFile}
        />
      )}

      {!inbox && (
        <DestinationUploadSection
          destinationState={destinationState}
          destinationAccess={destinationAccess}
          isUploading={isUploading}
          setUploadMessage={setUploadMessage}
        />
      )}

      {firstFile && !isUploading && (
        <div className="mt-6 space-y-4">
          <UploadReadOptions
            choices={readChoices}
            readAs={readAs}
            onReadAsChange={setReadAs}
            inferring={inferring}
            suggestion={suggestion}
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
                    : inbox
                      ? 'Import as a new run'
                      : 'Upload'}
              </Button>
            </div>
          )}
        </div>
      )}

      {firstFile && !('stagedId' in firstFile) && readAs === 'ambr250_station' && (
        <AmbrStationOptions
          key={`${scopeKey}:${reviewKey}`}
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
          key={`${scopeKey}:${reviewKey}`}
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

      {firstFile && readAs === 'specified_schema' && readOnlyReason === null && (
        <SpecifiedSchemaReview
          key={`${scopeKey}:${reviewKey}`}
          file={firstFile}
          timezone={timezoneStatus === 'loading' ? '' : selectedTimezone}
          busy={isUploading}
          blockedReason={
            destinationActive
              ? 'Choose “A new run on its own” to upload with a specified schema.'
              : null
          }
          resetConflict={plainUpload.previewConflict ? dismissUploadFailure : null}
          onUpload={(stagedId, options) =>
            void sendPlain(firstFile.name, () =>
              plainUpload.uploadStaged(firstFile, stagedId, 'timeseries', selectedTimezone, {
                specified_schema: options,
              })
            )
          }
        />
      )}

      {firstFile && readAs === 'layout' && (
        <LazyLayoutReview
          key={`${scopeKey}:${reviewKey}`}
          file={firstFile}
          timezone={selectedTimezone}
          busy={isUploading}
          blockedReason={destinationActive ? REVIEW_UNIT_REASON : null}
          onUpload={(stagedId, revisionId, fileKind) =>
            void sendPlain(firstFile.name, () =>
              plainUpload.promote(firstFile, stagedId, revisionId, fileKind, selectedTimezone)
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
