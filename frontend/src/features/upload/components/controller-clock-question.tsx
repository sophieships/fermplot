import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type { SourceFileRefusal } from '@/lib/api/endpoints/source-files';
import { formatTimestampIn } from '@/lib/format-timestamp';
import type { LayoutFields } from '@/lib/validation/source-files.schema';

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
  lastReading,
}: {
  sha256: string;
  timezone: string;
  context: SourceFileRefusal['context'];
  busy: boolean;
  onReview: (choice: LayoutFields) => void;
  onLeaveOut: () => void;
  lastReading?: string | null;
}) {
  const [start, setStart] = useState('');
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
    onReview({ sha256, row, column, recorded_at, uploaded_at, start_at: value });
  return (
    <fieldset className="mx-auto max-w-lg space-y-3" disabled={busy}>
      <legend className="font-medium">
        {reset
          ? `Row ${row} starts on ${day}. The instrument clock was probably reset. When did this part start?`
          : `This file starts on ${day}. The instrument clock was probably reset. When did it start?`}
      </legend>
      {reset && (
        <p className="text-sm">
          Previous reading at {formatTimestampIn(previous, zone, { seconds: true })}
        </p>
      )}
      <div className="space-y-1">
        <Label htmlFor="clock-start">Actual start ({zone})</Label>
        <Input
          id="clock-start"
          type="datetime-local"
          step="1"
          value={start}
          onChange={(event) => setStart(event.target.value)}
        />
        {lastReading && (
          <p className="text-sm">
            Last reading at {formatTimestampIn(lastReading, zone, { seconds: true })}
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
