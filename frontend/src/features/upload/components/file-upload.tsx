import type React from 'react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { StatusUnavailable } from '@/components/status-unavailable';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { type DropItem, ExperimentDrop, FolderInbox, LastDrop } from '@/features/upload-batch';
import { apiClient } from '@/lib/api/client';
import type { BoundUploadDestination } from '@/lib/api/endpoints/upload';
import { classifyPlainUpload, type FileUploadOutcome } from '@/lib/api/upload-outcome';
import { dynamic } from '@/lib/dynamic';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import {
  type DestinationAccess,
  useDestinationUploadSection,
} from '../hooks/use-destination-upload-section';
import { usePlainUpload } from '../hooks/use-plain-upload';
import { isAssayReader, useReadChoices } from '../hooks/use-read-choices';
import { type QueuedUpload, useUploadIngestion } from '../hooks/use-upload-ingestion';
import type { ChosenRun } from '../lib/layout-split';
import { fileIdentity } from '../lib/upload-destination';
import { AmbrStationOptions } from './ambr-station-options';
import { DestinationBoundAlert } from './destination-outcome';
import { DestinationUploadSection } from './destination-upload-section';
import { ExistingRunChoice } from './existing-run-choice';
import { FileDropZone, isSystemFile, SkippedFiles } from './file-drop-zone';
import { LazyAssayReaderMap, LazyLayoutReview } from './lazy-readers';
import {
  type PlainUploadEntry,
  PlainUploadTracker,
  ResolutionStatusDisplay,
  UploadCompleteAlert,
  UploadProgress,
} from './plain-upload-outcome';

import { SelectedFiles } from './selected-files';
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
const ONE_FILE_PER_RUN = 'Select one file at a time for this run.';

interface FileUploadProps {
  target?: {
    run: ChosenRun | null;
    fixed: boolean;
    check: () => Promise<string | null>;
    choose: (run: ChosenRun | null) => void;
  };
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

export default function FileUpload({
  target,
  onUploadComplete,
  onUploadQueued,
  onStatusUnavailableChange,
  scopeKey = 'unscoped',
  destinationAccess,
  initialDestination = null,
  onDestinationBound,
  readOnlyReason = null,
}: FileUploadProps): React.ReactElement {
  const run = target?.run;
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadMessage, setUploadMessage] = useState<string | null>(null);
  const [selectedTimezone, setSelectedTimezone] = useState<string>(run?.timezone ?? 'UTC');
  const [timezoneStatus, setTimezoneStatus] = useState<TimezoneStatus>(
    run?.timezone ? 'ready' : 'loading'
  );
  const [timezoneError, setTimezoneError] = useState<unknown>(null);
  const [timezoneAttempt, setTimezoneAttempt] = useState(0);
  const [plainUploads, setPlainUploads] = useState<PlainUploadEntry[]>([]);
  const plainUpload = usePlainUpload(run?.id);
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
    destinationAccess: run ? undefined : destinationAccess,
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
    if (run?.timezone) return;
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
  }, [timezoneAttempt, run?.timezone]);

  const retryTimezone = useCallback(() => {
    setTimezoneStatus('loading');
    setTimezoneAttempt((attempt) => attempt + 1);
  }, []);

  const firstFile = selectedFiles[0] ?? null;
  const {
    choices: readChoices,
    readAs,
    setReadAs,
    inferring,
    suggestion,
  } = useReadChoices(firstFile);

  const dropNumber = useRef(0);
  function addBatch(items: DropItem[]) {
    if (run) {
      setUploadMessage(ONE_FILE_PER_RUN);
      return;
    }
    const dropId = ++dropNumber.current;
    setBatch({
      scopeKey,
      items: [
        ...drop,
        ...selectedFiles.map((file) => ({ file, path: file.name, dropId: 0 })),
        ...items.map((item) => ({ ...item, dropId })),
      ],
    });
    setSelectedFiles([]);
    setUploadMessage(null);
    dismissUploadFailure();
  }

  function addFiles(files: File[]): void {
    if (run && selectedFiles.length + files.length > 1) {
      setUploadMessage(ONE_FILE_PER_RUN);
      return;
    }
    if (selectedFiles.length || drop.length)
      addBatch(files.map((file) => ({ file, path: file.name })));
    else setSelectedFiles(files);
    setUploadMessage(null);
    dismissUploadFailure();
  }

  function chooseRun(next: ChosenRun | null) {
    setUploadMessage(null);
    if (next?.timezone) {
      setSelectedTimezone(next.timezone);
      setTimezoneStatus('ready');
    } else if (run?.timezone) {
      setSelectedTimezone('');
      setTimezoneStatus('loading');
      setTimezoneAttempt(0);
    }
    target?.choose(next);
  }

  async function sendPlain(name: string, send: () => Promise<FileUploadOutcome | null>) {
    setIsUploading(true);
    setUploadProgress(0);
    setUploadMessage(null);

    if (target?.run) {
      const warning = await target.check();
      if (warning) {
        setIsUploading(false);
        setUploadMessage(warning);
        return;
      }
    }
    const data = await send();
    setIsUploading(false);
    setUploadProgress(100);
    if (data === null) {
      onUploadComplete?.(false, name);
      return;
    }
    setSelectedFiles([]);
    if (run) chooseRun(null);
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
        {
          key: `unavailable-${data.data_source_id}`,
          scope: scopeKey,
          unavailable: true,
        },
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
    setSelectedFiles((prev) => prev.filter((file) => file.name !== fileName));
  }

  const fileKey = firstFile && `${scopeKey}:${fileIdentity(firstFile)}`;

  return (
    <div className="rounded-lg border bg-card p-6 shadow-sm">
      <FileDropZone
        multiple={!run}
        readOnlyReason={readOnlyReason}
        onFiles={addFiles}
        onBatch={addBatch}
      />
      {!drop.length && !readOnlyReason && <LastDrop key={scopeKey} scopeKey={scopeKey} />}
      {!run &&
        !target?.fixed &&
        !readOnlyReason &&
        !firstFile &&
        !drop.length &&
        !destinationActive &&
        !destinationLocked &&
        !isUploading && <FolderInbox key={'inbox-' + scopeKey} onReview={addBatch} />}
      <SkippedFiles skipped={skipped} />
      {drop.length > skipped.length && !readOnlyReason && (
        <ExperimentDrop
          key={scopeKey}
          timezone={timezoneStatus === 'loading' ? '' : selectedTimezone}
          onZone={setSelectedTimezone}
          onQueued={onUploadQueued}
          items={drop.filter((item) => !skipped.includes(item))}
          remove={(item) =>
            setBatch((current) => ({
              ...current,
              items: current.items.filter((row) => row !== item),
            }))
          }
        />
      )}

      <SelectedFiles files={selectedFiles} locked={destinationLocked} onRemove={removeFile} />

      {target &&
        !drop.length &&
        !target.fixed &&
        !readOnlyReason &&
        !destinationActive &&
        selectedFiles.length <= 1 &&
        (run || !isAssayReader(readAs)) && (
          <ExistingRunChoice
            key={scopeKey}
            run={target.run}
            disabled={isUploading || destinationLocked}
            onChange={chooseRun}
          />
        )}
      {!drop.length && (
        <DestinationUploadSection
          destinationState={destinationState}
          destinationAccess={destinationAccess}
          isUploading={isUploading}
          setUploadMessage={setUploadMessage}
        />
      )}

      {selectedFiles.length > 0 && !isUploading && (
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
          key={fileKey}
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
        <LazyAssayReaderMap
          fixedRun={!!run}
          key={fileKey}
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
          key={fileKey}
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
          key={fileKey}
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

      {isUploading && <UploadProgress uploadProgress={uploadProgress} />}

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
        <Alert variant={boundDestination ? 'success' : 'error'} size="sm" className="mt-4">
          <AlertDescription className="block text-center">
            {uploadMessage ?? plainUpload.error}
          </AlertDescription>
        </Alert>
      )}
    </div>
  );
}
