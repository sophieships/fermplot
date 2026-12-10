export const NO_TIMESTAMP = '--';

const DAY_MONTH = { day: 'numeric', month: 'short' } as const;
const DATE = { ...DAY_MONTH, year: 'numeric' } as const;
const TIME = { hour: '2-digit', minute: '2-digit', hour12: false } as const;
const ZONE = { timeZoneName: 'short' } as const;

const STYLES = {
  date: DATE,
  timestamp: { ...DATE, ...TIME, ...ZONE },
  zonelessTimestamp: { ...DATE, ...TIME },
  secondsTimestamp: { ...DATE, ...TIME, second: '2-digit', ...ZONE },
  clock: { ...DAY_MONTH, ...TIME },
  zonedClock: { ...DAY_MONTH, ...TIME, ...ZONE },
} satisfies Record<string, Intl.DateTimeFormatOptions>;

type TimestampStyle = keyof typeof STYLES;

// Constructing an Intl.DateTimeFormat costs more than formatting with one, and chart axes
// format a label per tick on every redraw.
const formats = new Map<string, Intl.DateTimeFormat>();

// `en-GB`, not the browser's locale: the design writes `19 Feb 2025, 20:00` and an `en-US`
// machine would print `Feb 19, 2025`. The zone is still the reader's unless one is named.
// `en-GB` abbreviates September as `Sept`; the design gives every month three letters.
function formatIn(date: Date, style: TimestampStyle, timeZone?: string): string {
  const key = `${style}|${timeZone ?? ''}`;
  let format = formats.get(key);
  if (!format) {
    format = new Intl.DateTimeFormat('en-GB', { ...STYLES[style], timeZone });
    formats.set(key, format);
  }
  return format
    .formatToParts(date)
    .map((part) => (part.type === 'month' ? part.value.slice(0, 3) : part.value))
    .join('');
}

const ZONE_NAME_FORMAT = new Intl.DateTimeFormat('en-GB', ZONE);

interface ZonedDateTime {
  equals(other: ZonedDateTime): boolean;
}

declare const Temporal: { ZonedDateTime: new (epoch: bigint, timeZone: string) => ZonedDateTime };

export function resolveTimeZone(
  timeZone: string | null | undefined
): { timeZone: string; isLocal: boolean } | null {
  if (!timeZone) return null;
  try {
    const resolved = new Intl.DateTimeFormat('en-GB', { timeZone }).resolvedOptions().timeZone;
    const local = new Intl.DateTimeFormat('en-GB').resolvedOptions().timeZone;
    return { timeZone: resolved, isLocal: sameTimeZone(resolved, local) };
  } catch (error) {
    if (!(error instanceof RangeError)) throw error;
    return null;
  }
}

function sameTimeZone(first: string, second: string): boolean {
  if (first === second) return true;
  // Temporal canonicalizes aliases that some browsers preserve in resolvedOptions().
  if (typeof Temporal === 'undefined') return false;
  const epoch = BigInt(0);
  return new Temporal.ZonedDateTime(epoch, first).equals(new Temporal.ZonedDateTime(epoch, second));
}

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
  return date ? formatIn(date, 'date') : fallback;
}

export function formatTimestamp(
  value: string | Date | null | undefined,
  fallback: string = NO_TIMESTAMP
): string {
  const date = toDate(value);
  return date ? formatIn(date, 'timestamp') : fallback;
}

/** In a named zone: an instant read from a file, shown on the wall clock the file was read in. */
export function formatTimestampIn(
  value: string | Date | null | undefined,
  timeZone: string,
  { seconds = false }: { seconds?: boolean } = {}
): string {
  const date = toDate(value);
  return date ? formatIn(date, seconds ? 'secondsTimestamp' : 'timestamp', timeZone) : NO_TIMESTAMP;
}

/** Day, month and time without the year, for chart axes and the readouts beside them. */
export function formatClock(
  date: Date,
  { timeZone, zoned = false }: { timeZone?: string; zoned?: boolean } = {}
): string {
  return formatIn(date, zoned ? 'zonedClock' : 'clock', timeZone);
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
  return date ? formatIn(date, 'zonelessTimestamp') : fallback;
}

export function localZoneName(at: Date = new Date()): string {
  return (
    ZONE_NAME_FORMAT.formatToParts(at).find((part) => part.type === 'timeZoneName')?.value ?? ''
  );
}
