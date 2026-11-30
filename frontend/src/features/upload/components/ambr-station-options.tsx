'use client';

import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type { AmbrUploadOptions } from '@/lib/api/endpoints/upload';
import { AmbrIntervalSchema } from '@/lib/validation/file-upload.schema';
import type { TimezoneStatus } from './upload-read-options';

const PROPOSED_TIMEZONE = 'UTC';
const BLOCKED_REASON = 'An ambr 250 station uploads as a new run, not into a planned unit.';

export function AmbrStationOptions({
  timezone,
  timezoneStatus,
  onTimezoneChange,
  busy,
  blocked,
  onUpload,
}: {
  timezone: string;
  timezoneStatus: TimezoneStatus;
  onTimezoneChange: (timezone: string) => void;
  busy: boolean;
  blocked: boolean;
  onUpload: (options: AmbrUploadOptions | null) => void;
}) {
  const [confirmedTimezone, setConfirmedTimezone] = useState<string | null>(null);
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const proposed = useRef(false);

  useEffect(() => {
    if (proposed.current || timezoneStatus === 'loading') return;
    proposed.current = true;
    onTimezoneChange(PROPOSED_TIMEZONE);
  }, [timezoneStatus, onTimezoneChange]);

  const interval = AmbrIntervalSchema.safeParse({ start, end });
  const issues = interval.success ? [] : interval.error.issues;
  const issueFor = (field: 'start' | 'end') =>
    issues.find((issue) => issue.path[0] === field)?.message ?? null;
  const confirmed = timezone !== '' && confirmedTimezone === timezone;

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">
        Build the ZIP with <code>scripts/pack_ambr_station.py</code>.
      </p>
      <div className="space-y-1">
        <Label>
          <Checkbox
            checked={confirmed}
            disabled={!timezone}
            onCheckedChange={(checked) => setConfirmedTimezone(checked === true ? timezone : null)}
          />
          The station clock reads {timezone || 'no timezone'}
        </Label>
        <p className="text-xs text-muted-foreground">
          ambr 250 clocks have read UTC: the naive times fall in the missing Los Angeles DST hour,
          and DateTimeAppliedAtUTC holds the same times.
        </p>
      </div>
      <fieldset className="grid gap-4 md:grid-cols-2">
        <legend className="mb-1 text-sm font-medium text-foreground">Interval</legend>
        {(
          [
            ['start', 'Start', start, setStart],
            ['end', 'End', end, setEnd],
          ] as const
        ).map(([field, label, value, setValue]) => {
          const issue = issueFor(field);
          return (
            <div key={field} className="space-y-1">
              <Label htmlFor={`ambr-interval-${field}`}>{label}</Label>
              <Input
                id={`ambr-interval-${field}`}
                value={value}
                placeholder="YYYY-MM-DDTHH:MM:SS"
                aria-invalid={issue !== null}
                aria-describedby={issue ? `ambr-interval-${field}-issue` : undefined}
                onChange={(event) => setValue(event.target.value)}
              />
              {issue && (
                <p id={`ambr-interval-${field}-issue`} className="text-xs text-destructive">
                  {issue}
                </p>
              )}
            </div>
          );
        })}
      </fieldset>
      {blocked && <p className="text-sm text-muted-foreground">{BLOCKED_REASON}</p>}
      <div className="text-center">
        <Button
          type="button"
          size="lg"
          disabled={busy || blocked || !confirmed || !interval.success}
          onClick={() => {
            if (!interval.success) return;
            onUpload(interval.data ? { interval: interval.data } : null);
          }}
        >
          Upload
        </Button>
      </div>
    </div>
  );
}
