import { LoadError } from '@/components/load-error';
import type { AssayReaderName } from '@/lib/api/endpoints/source-files';
import type { UploadFileKind } from '@/lib/api/endpoints/upload';

export type ReadAs = UploadFileKind | AssayReaderName | 'layout' | 'specified_schema';
export type TimezoneStatus = 'loading' | 'ready' | 'error';

const READ_AS: { value: ReadAs; label: string; always?: true }[] = [
  { value: 'timeseries', label: 'Time-series measurements', always: true },
  { value: 'assay', label: 'Sample and assay results', always: true },
  { value: 'specified_schema', label: 'Specified schema' },
  { value: 'ambr250_station', label: 'ambr 250 station' },
  { value: 'cedex_bio_ht', label: 'Cedex Bio HT export' },
  { value: 'vi_cell_xr', label: 'Vi-CELL XR report' },
  { value: 'nucleoview', label: 'NucleoView NC-200 report' },
  { value: 'layout', label: 'Another layout, reviewed', always: true },
];

export function readAsLabel(value: string): string {
  return READ_AS.find((kind) => kind.value === value)?.label ?? value;
}

export const COMMON_TIMEZONES = [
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

export const SELECT_CLASS =
  'w-full px-3 py-2 bg-background border border-input rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-primary';

export function UploadReadOptions({
  choices,
  readAs,
  onReadAsChange,
  inferring,
  suggestion,
  locked,
  timezone,
  onTimezoneChange,
  timezoneStatus,
  timezoneError,
  onTimezoneRetry,
}: {
  choices: readonly ReadAs[];
  readAs: ReadAs | null;
  onReadAsChange: (readAs: ReadAs) => void;
  inferring: boolean;
  suggestion?: AssayReaderName | null;
  locked: boolean;
  timezone: string;
  onTimezoneChange: (timezone: string) => void;
  timezoneStatus: TimezoneStatus;
  timezoneError: unknown;
  onTimezoneRetry: () => void;
}) {
  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,15rem),1fr))] gap-4">
      <div>
        <label
          htmlFor="file-kind-select"
          className="block text-sm font-medium text-foreground mb-1"
        >
          Read file as
        </label>
        <select
          id="file-kind-select"
          value={readAs ?? ''}
          disabled={locked}
          onChange={(e) => onReadAsChange(e.target.value as ReadAs)}
          className={SELECT_CLASS}
        >
          {!readAs && (
            <option value="" disabled>
              {inferring ? 'Reading the header…' : 'Choose how to read this file'}
            </option>
          )}
          {READ_AS.filter((kind) => kind.always || choices.includes(kind.value)).map((kind) => (
            <option key={kind.value} value={kind.value} disabled={!choices.includes(kind.value)}>
              {kind.label}
              {suggestion === kind.value ? ' (possible match)' : ''}
            </option>
          ))}
        </select>
      </div>
      <div>
        <label htmlFor="timezone-select" className="block text-sm font-medium text-foreground mb-1">
          Data timezone
        </label>
        <select
          id="timezone-select"
          value={timezone}
          onChange={(e) => onTimezoneChange(e.target.value)}
          disabled={timezoneStatus === 'loading' || locked}
          aria-describedby={
            timezoneStatus === 'loading'
              ? 'timezone-help'
              : timezoneStatus === 'error'
                ? 'timezone-status'
                : undefined
          }
          className={SELECT_CLASS}
        >
          {!timezone && (
            <option value="" disabled>
              Select a timezone
            </option>
          )}
          {timezone && !COMMON_TIMEZONES.some((tz) => tz.value === timezone) && (
            <option value={timezone}>{timezone}</option>
          )}
          {COMMON_TIMEZONES.map((tz) => (
            <option key={tz.value} value={tz.value}>
              {tz.label}
            </option>
          ))}
        </select>
        {timezoneStatus === 'loading' && (
          <p id="timezone-help" className="mt-1 text-xs text-muted-foreground">
            Loading the workspace default timezone...
          </p>
        )}
        {timezoneStatus === 'error' && (
          <div id="timezone-status" className="mt-2">
            <LoadError error={timezoneError} onRetry={onTimezoneRetry} />
          </div>
        )}
      </div>
    </div>
  );
}
