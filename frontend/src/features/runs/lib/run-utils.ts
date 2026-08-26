/**
 * How much of an experiment's UUID stands in for its name, wherever the name is
 * unavailable.
 *
 * Long enough to tell two experiments apart in one list, short enough that it does not read
 * as the identifier being the answer.
 */
export const EXPERIMENT_ID_LABEL_LENGTH = 8;

export function experimentIdLabel(experimentId: string): string {
  return experimentId.slice(0, EXPERIMENT_ID_LABEL_LENGTH);
}

/**
 * What a missing timestamp prints as, matching the tables' other absent values.
 */
export const NO_TIMESTAMP = '--';

/**
 * The reader's own clock, in a fixed English format.
 *
 * `en-GB` rather than the browser's locale: the design writes `19 Feb 2025, 20:00`, and a
 * reader whose machine is set to `en-US` would otherwise get `Feb 19, 2025` on the same
 * screen as a spec that says otherwise. The *zone* is still the reader's — only the
 * spelling is pinned.
 */
const DATE_FORMAT = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
});

const TIMESTAMP_FORMAT = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
  // Whatever the platform can name it: `UTC`, `GMT+8`, `PST`. Without it the same wall
  // clock reads identically in Basel and Singapore while meaning different instants.
  timeZoneName: 'short',
});

function toDate(value: string | Date | null | undefined): Date | null {
  if (value === null || value === undefined || value === '') return null;
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

/**
 * A run timestamp as a date alone: `19 Feb 2025`.
 *
 * The runs list's Started column is 112px wide and its rows are 28 or 38 tall, so it shows
 * the day and hands the exact instant to `runTimestampTitle` on hover. Detail surfaces,
 * which have the room, use `formatRunTimestamp` instead.
 */
export function formatRunDate(value: string | Date | null | undefined): string {
  const date = toDate(value);
  return date ? DATE_FORMAT.format(date) : NO_TIMESTAMP;
}

/**
 * A run timestamp in full: `19 Feb 2025, 20:00 GMT+8`.
 *
 * One formatter for the run header, the Overview and Events tabs and anywhere else an
 * instant is printed, so a run's Started reads the same everywhere (#559, #583). It
 * replaced `toLocaleString()`, which printed `8/16/2026, 7:37:36 PM` — seconds nobody
 * reads, month-first order, and no zone at all, on a screen where the runs table was
 * simultaneously printing the same instant in UTC.
 */
export function formatRunTimestamp(value: string | Date | null | undefined): string {
  const date = toDate(value);
  return date ? TIMESTAMP_FORMAT.format(date) : NO_TIMESTAMP;
}

/**
 * The unambiguous form, for a `title` attribute: `2025-02-19T20:00+08:00`.
 *
 * ISO 8601 in the reader's own zone, offset included. A rendered date is a claim about an
 * instant that only an offset can settle, and hover is where that belongs — the cell has
 * no room for it and most readers never need it.
 */
export function runTimestampTitle(value: string | Date | null | undefined): string | undefined {
  const date = toDate(value);
  if (!date) return undefined;
  const offsetMinutes = -date.getTimezoneOffset();
  const sign = offsetMinutes < 0 ? '-' : '+';
  const absolute = Math.abs(offsetMinutes);
  const pad = (part: number) => String(part).padStart(2, '0');
  const wallClock = new Date(date.getTime() + offsetMinutes * 60_000).toISOString().slice(0, 16);
  return `${wallClock}${sign}${pad(Math.floor(absolute / 60))}:${pad(absolute % 60)}`;
}

/**
 * Elapsed time as hours, or as days and hours once it passes a day.
 *
 * The column exists because most runs arrive as a CSV of elapsed hours and have no
 * absolute start or end at all: their Start Time and End Time cells are honestly empty,
 * and how long the run lasted is the thing the reader was looking for in them.
 *
 * Days start at 24 h, not 48: the old threshold printed a day-and-a-half run as `36.0 h`
 * beside a two-day one as `2 d`, so two adjacent rows measured the same quantity in
 * different units and neither could be read against the other (#538).
 */
export function formatDuration(hours: number | undefined): string {
  if (hours === undefined || !Number.isFinite(hours)) return '--';
  if (hours < 1) return `${hours.toFixed(2)} h`;
  if (hours < 24) return `${hours.toFixed(1)} h`;
  const days = Math.floor(hours / 24);
  const remainder = Math.round(hours - days * 24);
  // 47.6 h is 1 d and 23.6 h; rounding the remainder on its own would print `1 d 24 h`.
  if (remainder === 24) return `${days + 1} d`;
  return remainder === 0 ? `${days} d` : `${days} d ${remainder} h`;
}
