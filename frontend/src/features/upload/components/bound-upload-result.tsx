import type { IngestionJobDetail } from '@/lib/api/endpoints/ingestions';
import { countLabel } from '@/lib/count-label';
import { ResolutionStatusDisplay } from './plain-upload-outcome';

/** What an upload into a planned unit read, left out and could not match. */
export function BoundUploadResult({
  result,
}: {
  result: NonNullable<IngestionJobDetail['result']>;
}) {
  return (
    <>
      <div className="mt-2 space-y-1">
        {result.omitted_readings ? (
          <p className="text-warning">{countLabel(result.omitted_readings, 'reading')} left out</p>
        ) : null}
        <div className="flex justify-between">
          <span className="text-current/80">Input rows</span>
          <span className="font-mono">{result.rows_processed}</span>
        </div>
        <div className="flex justify-between">
          <span className="text-current/80">Columns Detected:</span>
          <span className="font-mono">{result.columns_detected.length}</span>
        </div>
      </div>
      {result.resolution_status && <ResolutionStatusDisplay status={result.resolution_status} />}
    </>
  );
}
