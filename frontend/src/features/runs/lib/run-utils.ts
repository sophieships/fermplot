export const EXPERIMENT_ID_LABEL_LENGTH = 8;

export function experimentIdLabel(experimentId: string): string {
  return experimentId.slice(0, EXPERIMENT_ID_LABEL_LENGTH);
}

export const NO_TIMESTAMP = '--';

// `en-GB`, not the browser's locale: the design writes `19 Feb 2025, 20:00` and an `en-US`
// machine would print `Feb 19, 2025`. The zone is still the reader's.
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
  timeZoneName: 'short',
});

function toDate(value: string | Date | null | undefined): Date | null {
  if (value === null || value === undefined || value === '') return null;
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function formatRunDate(value: string | Date | null | undefined): string {
  const date = toDate(value);
  return date ? DATE_FORMAT.format(date) : NO_TIMESTAMP;
}

export function formatRunTimestamp(value: string | Date | null | undefined): string {
  const date = toDate(value);
  return date ? TIMESTAMP_FORMAT.format(date) : NO_TIMESTAMP;
}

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

// Days start at 24 h, not 48: `36.0 h` beside `2 d` measured the same quantity in
// different units (#538).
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
