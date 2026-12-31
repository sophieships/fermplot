import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type { SourceFileRefusal } from '@/lib/api/endpoints/source-files';
import { formatTimestampIn } from '@/lib/format-timestamp';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import { useUploadRuns } from '../hooks/use-assay-reader';

const date = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'long',
  year: 'numeric',
  timeZone: 'UTC',
});

export function ControllerClockQuestion({
  sha256,
  timezone,
  context,
  busy,
  onReview,
  onLeaveOut,
}: {
  sha256: string;
  timezone: string;
  context: SourceFileRefusal['context'];
  busy: boolean;
  onReview: (choice: LayoutFields, runId: string) => void;
  onLeaveOut: () => void;
}) {
  const [start, setStart] = useState('');
  const [runId, setRunId] = useState('');
  const runs = useUploadRuns();
  const last = runs.data?.runs.find((run) => run.id === runId)?.run_end_ts_utc;
  const { row, column, recorded_at, uploaded_at, previous, instrument_date } = context;
  if (
    typeof row !== 'number' ||
    typeof column !== 'number' ||
    typeof uploaded_at !== 'string' ||
    typeof recorded_at !== 'string' ||
    typeof instrument_date !== 'string'
  ) {
    return <p>The instrument date is missing. Review the file again.</p>;
  }
  const reset = typeof previous === 'string';
  const day = date.format(new Date(instrument_date));
  const zone = timezone || 'UTC';
  const choose = (value: string | null) =>
    onReview({ sha256, row, column, recorded_at, uploaded_at, start_at: value }, runId);
  return (
    <fieldset className="mx-auto max-w-lg space-y-3" disabled={busy}>
      <legend className="font-medium">
        {reset
          ? `Row ${row} starts on ${day}. The instrument clock was probably reset. When did this part start?`
          : `This file starts on ${day}. The instrument clock was probably reset. When did it start?`}
      </legend>
      {reset && (
        <p className="text-sm">
          Previous reading at {formatTimestampIn(previous, 'UTC', { seconds: true })}
        </p>
      )}
      <div className="space-y-1">
        <Label htmlFor="clock-run">Add to run</Label>
        <select
          id="clock-run"
          className="w-full rounded-md border border-input bg-background p-2 text-sm"
          value={runId}
          onChange={(e) => setRunId(e.target.value)}
        >
          <option value="">New run</option>
          {runs.data?.runs.map((run) => (
            <option key={run.id} value={run.id}>
              {run.name}
            </option>
          ))}
        </select>
        {runs.isError && <LoadError error={runs.error} onRetry={() => void runs.refetch()} />}
      </div>
      <div className="space-y-1">
        <Label htmlFor="clock-start">Actual start ({zone})</Label>
        <Input
          id="clock-start"
          type="datetime-local"
          step="1"
          value={start}
          onChange={(event) => setStart(event.target.value)}
        />
        {last && (
          <p className="text-sm">
            Last reading at {formatTimestampIn(last, zone, { seconds: true })}
          </p>
        )}
      </div>
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          disabled={!start}
          onClick={() => choose(zone === 'UTC' ? new Date(start + 'Z').toISOString() : start)}
        >
          Use this start
        </Button>
        <Button type="button" variant="outline" onClick={() => choose(null)}>
          The dates are right
        </Button>
        <Button type="button" variant="ghost" onClick={onLeaveOut}>
          Leave this file out
        </Button>
      </div>
    </fieldset>
  );
}
