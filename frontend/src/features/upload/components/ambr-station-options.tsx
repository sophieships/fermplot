import { useEffect, useRef, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type { StationChannel } from '@/lib/api/endpoints/source-files';
import type { AmbrUploadOptions } from '@/lib/api/endpoints/upload';
import { AmbrIntervalSchema } from '@/lib/validation/file-upload.schema';
import { useStationChannels } from '../hooks/use-station-channels';
import { channelReason } from '../lib/ambr-refusals';
import type { TimezoneStatus } from './upload-read-options';

const PROPOSED_TIMEZONE = 'UTC';
const BLOCKED_REASON = 'An ambr 250 station uploads as a new run, not into a planned unit.';
const NO_CHANNEL_REASON = 'Choose at least one channel.';

function StationChannels({
  channels,
  isChecked,
  onCheck,
}: {
  channels: StationChannel[];
  isChecked: (channel: StationChannel) => boolean;
  onCheck: (key: string, checked: boolean) => void;
}) {
  return (
    <fieldset className="space-y-2">
      <legend className="mb-1 text-sm font-medium text-foreground">Channels</legend>
      <ul className="max-h-80 space-y-1 overflow-y-auto">
        {channels.map((channel, index) => {
          const reasonId = `ambr-channel-${index}-reason`;
          return (
            <li key={channel.variable_key}>
              <Label variant="option">
                <Checkbox
                  checked={isChecked(channel)}
                  disabled={channel.code !== null}
                  aria-describedby={channel.code === null ? undefined : reasonId}
                  onCheckedChange={(checked) => onCheck(channel.variable_key, checked === true)}
                />
                {channel.variable_key}
              </Label>
              {channel.code !== null && (
                <p id={reasonId} className="ml-6 text-xs text-muted-foreground">
                  {channelReason(channel.code)}
                </p>
              )}
            </li>
          );
        })}
      </ul>
    </fieldset>
  );
}

export function AmbrStationOptions({
  file,
  timezone,
  timezoneStatus,
  onTimezoneChange,
  busy,
  blocked,
  onUpload,
}: {
  file: File;
  timezone: string;
  timezoneStatus: TimezoneStatus;
  onTimezoneChange: (timezone: string) => void;
  busy: boolean;
  blocked: boolean;
  onUpload: (stagedId: string, options: AmbrUploadOptions) => void;
}) {
  const [confirmedTimezone, setConfirmedTimezone] = useState<string | null>(null);
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const [picked, setPicked] = useState<Readonly<Record<string, boolean>>>({});
  const station = useStationChannels(file);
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
  const isChecked = (channel: StationChannel) =>
    channel.code === null && (picked[channel.variable_key] ?? channel.default);
  const chosen = (station.channels ?? []).filter(isChecked).map((channel) => channel.variable_key);
  const { stagedId } = station;

  return (
    <div className="mt-4 space-y-4">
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
      {station.reading && <p className="text-sm text-muted-foreground">Reading channels…</p>}
      {station.stageError && <LoadError error={station.stageError} onRetry={station.retryStage} />}
      {station.error && (
        <Alert variant="error">
          <AlertDescription>{station.error}</AlertDescription>
        </Alert>
      )}
      {station.loadError && <LoadError error={station.loadError} onRetry={station.reload} />}
      {station.channels && (
        <StationChannels
          channels={station.channels}
          isChecked={isChecked}
          onCheck={(key, checked) => setPicked((current) => ({ ...current, [key]: checked }))}
        />
      )}
      {station.channels && chosen.length === 0 && (
        <p className="text-sm text-muted-foreground">{NO_CHANNEL_REASON}</p>
      )}
      {blocked && <p className="text-sm text-muted-foreground">{BLOCKED_REASON}</p>}
      <div className="text-center">
        <Button
          type="button"
          size="lg"
          disabled={
            busy || blocked || !confirmed || !interval.success || !stagedId || chosen.length === 0
          }
          onClick={() => {
            if (!interval.success || !stagedId) return;
            onUpload(stagedId, {
              channels: chosen,
              ...(interval.data && { interval: interval.data }),
            });
          }}
        >
          Upload
        </Button>
      </div>
    </div>
  );
}
