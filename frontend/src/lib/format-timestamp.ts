export const NO_TIMESTAMP = '--';

// `en-GB`, not the browser's locale: the design writes `19 Feb 2025, 20:00` and an `en-US`
// machine would print `Feb 19, 2025`. The zone is still the reader's.
const DATE_FORMAT = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
});

const TIMESTAMP_OPTIONS: Intl.DateTimeFormatOptions = {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
  timeZoneName: 'short',
};

const TIMESTAMP_FORMAT = new Intl.DateTimeFormat('en-GB', TIMESTAMP_OPTIONS);

const ZONELESS_TIMESTAMP_FORMAT = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
});

const ZONE_NAME_FORMAT = new Intl.DateTimeFormat('en-GB', { timeZoneName: 'short' });

function toDate(value: string | Date | null | undefined): Date | null {
  if (value === null || value === undefined || value === '') return null;
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function formatDate(
  value: string | Date | null | undefined,
  fallback: string = NO_TIMESTAMP
): string {
  const date = toDate(value);
  return date ? DATE_FORMAT.format(date) : fallback;
}

export function formatTimestamp(
  value: string | Date | null | undefined,
  fallback: string = NO_TIMESTAMP
): string {
  const date = toDate(value);
  return date ? TIMESTAMP_FORMAT.format(date) : fallback;
}

/** In a named zone: an instant read from a file, shown on the wall clock the file was read in. */
export function formatTimestampIn(
  value: string | Date | null | undefined,
  timeZone: string
): string {
  const date = toDate(value);
  return date
    ? new Intl.DateTimeFormat('en-GB', { ...TIMESTAMP_OPTIONS, timeZone }).format(date)
    : NO_TIMESTAMP;
}

export function timestampTitle(value: string | Date | null | undefined): string | undefined {
  const date = toDate(value);
  if (!date) return undefined;
  const offsetMinutes = -date.getTimezoneOffset();
  const sign = offsetMinutes < 0 ? '-' : '+';
  const absolute = Math.abs(offsetMinutes);
  const pad = (part: number) => String(part).padStart(2, '0');
  const wallClock = new Date(date.getTime() + offsetMinutes * 60_000).toISOString().slice(0, 16);
  return `${wallClock}${sign}${pad(Math.floor(absolute / 60))}:${pad(absolute % 60)}`;
}

/** For a list that names the reader's zone once, in its heading. */
export function formatZonelessTimestamp(
  value: string | Date | null | undefined,
  fallback: string = NO_TIMESTAMP
): string {
  const date = toDate(value);
  return date ? ZONELESS_TIMESTAMP_FORMAT.format(date) : fallback;
}

export function localZoneName(at: Date = new Date()): string {
  return ZONE_NAME_FORMAT.formatToParts(at).find((part) => part.type === 'timeZoneName')?.value ?? '';
}
