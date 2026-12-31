import { Link } from '@tanstack/react-router';
import type React from 'react';
import { ExcelTimeNote } from '@/components/excel-time-note';
import { StatusUnavailable } from '@/components/status-unavailable';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import type { SourceProfileReference } from '@/lib/api/endpoints/source-profiles';
import type { FileUploadResponse } from '@/lib/api/endpoints/upload';
import { countLabel } from '@/lib/count-label';
import {
  type QueuedUpload,
  type UploadCompletion,
  useUploadIngestion,
} from '../hooks/use-upload-ingestion';
import {
  SourceProfileLine,
  UploadIngestionFailureAlert,
  UploadQueuedAlert,
  UploadUnreportedAlert,
} from './upload-ingestion-outcome';

/** Follows one accepted plain upload to its own outcome, beside any others still in flight. */
export function PlainUploadTracker({
  scopeKey,
  upload,
  onUploadComplete,
  onStatusUnavailableChange,
  setUploadMessage,
}: {
  scopeKey: string;
  upload: QueuedUpload;
  onUploadComplete?: (success: boolean, fileName?: string) => void;
  onStatusUnavailableChange?: (unavailable: boolean) => void;
  setUploadMessage: (message: string | null) => void;
}): React.ReactElement {
  const ingestion = useUploadIngestion({
    scopeKey,
    initialUpload: upload,
    onUploadComplete,
    onStatusUnavailableChange,
    setUploadMessage,
  });
  const { acceptedUpload, jobDetail, backendResponse, pollError } = ingestion;
  return (
    <>
      {ingestion.isProcessing && pollError !== null && (
        <div className="mt-4">
          <StatusUnavailable {...ingestion.statusRead} />
        </div>
      )}
      {ingestion.isProcessing && acceptedUpload && (
        <UploadQueuedAlert acceptedUpload={acceptedUpload} jobDetail={jobDetail} />
      )}
      {ingestion.isTerminalFailure && acceptedUpload && jobDetail && (
        <UploadIngestionFailureAlert
          acceptedUpload={acceptedUpload}
          jobDetail={jobDetail}
          isRetrying={ingestion.isRetrying}
          retryJob={ingestion.retryJob}
        />
      )}
      {ingestion.isUnreportedOutcome && jobDetail && (
        <UploadUnreportedAlert jobDetail={jobDetail} />
      )}
      {backendResponse && (
        <UploadCompleteAlert
          details={jobDetail?.step_details}
          response={backendResponse}
          profile={upload.run?.source_profile}
        />
      )}
    </>
  );
}

// A time range is a plain array on the wire (see file-upload.schema.ts); a malformed one drops this row, not the success panel.
function formatTimeRange(range: number[]): string {
  if (range.length < 2) {
    return 'unavailable';
  }
  return `${range[0].toFixed(1)}h - ${range[1].toFixed(1)}h`;
}

export function UploadCompleteAlert({
  response,
  details,
  profile,
}: {
  response: UploadCompletion;
  details?: Record<string, unknown>;
  profile?: SourceProfileReference | null;
}): React.ReactElement {
  const curate = details?.curate;
  const count =
    curate && typeof curate === 'object' && 'rows_curated' in curate ? curate.rows_curated : null;
  return (
    <Alert variant={response.omitted_readings ? 'warning' : 'success'} size="lg" className="mt-4">
      <AlertTitle className="mb-2">
        {response.omitted_readings
          ? `Imported with ${countLabel(response.omitted_readings, 'reading')} left out`
          : response.is_duplicate
            ? 'Duplicate upload recognized'
            : 'Ingestion complete'}
      </AlertTitle>
      <AlertDescription size="sm" className="block">
        {response.is_duplicate ? (
          <p>
            This file already exists in run <span className="font-mono">{response.run_id}</span>. No
            new rows were added.
          </p>
        ) : (
          <div className="space-y-2">
            <div className="flex justify-between">
              <span className="text-current/80">Input rows</span>
              <span className="font-mono">{response.rows_processed}</span>
            </div>
            <div className="flex justify-between">
              {typeof count === 'number' && <span>{countLabel(count, 'reading')} imported</span>}
              <span className="text-current/80">Columns detected</span>
              <span className="font-mono">{response.columns_detected.length}</span>
            </div>
            {Object.keys(response.time_ranges).length > 0 && (
              <div className="mt-3">
                <span className="text-current/80">Time ranges</span>
                <div className="mt-1 max-h-24 overflow-y-auto">
                  {Object.entries(response.time_ranges)
                    .slice(0, 5)
                    .map(([variable, range]) => (
                      <div key={variable} className="flex justify-between text-xs">
                        <span className="text-current/80 truncate max-w-[120px]">{variable}:</span>
                        <span className="font-mono">{formatTimeRange(range)}</span>
                      </div>
                    ))}
                  {Object.keys(response.time_ranges).length > 5 && (
                    <div className="text-xs text-current/80 italic">
                      ...and {Object.keys(response.time_ranges).length - 5} more variables
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>
        )}
        <ExcelTimeNote rows={response.excel_time_rows} filename={response.filename} />
        <SourceProfileLine profile={profile} />
        <div className="mt-3">
          <Link to="/runs/$id" params={{ id: response.run_id }} className="font-medium underline">
            View run
          </Link>
        </div>
        {response.resolution_status && (
          <ResolutionStatusDisplay status={response.resolution_status} />
        )}
      </AlertDescription>
    </Alert>
  );
}

interface ResolutionStatusDisplayProps {
  status: NonNullable<FileUploadResponse['resolution_status']>;
}

export function ResolutionStatusDisplay({
  status,
}: ResolutionStatusDisplayProps): React.ReactElement | null {
  const hasAmbiguous = Object.keys(status.ambiguous).length > 0;
  const unresolved = status.unresolved ?? [];
  const hasUnresolved = unresolved.length > 0;

  if (!hasAmbiguous && !hasUnresolved) {
    return null;
  }

  return (
    <div className="mt-4 border-t border-current/25 pt-3 text-xs">
      <div className="font-medium mb-2">Metric resolution</div>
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
      {hasUnresolved && (
        <div>
          <span className="font-medium">Needs mapping:</span> {unresolved.join(', ')}
        </div>
      )}
    </div>
  );
}

export function UploadProgress({ uploadProgress }: { uploadProgress: number }) {
  return (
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
  );
}
