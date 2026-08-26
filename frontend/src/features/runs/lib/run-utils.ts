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
 * A wire timestamp as local wall-clock text, or the tables' `--` when there is none.
 *
 * Shared by the run header and the Overview tab so one run's Started reads identically
 * wherever it appears on the page.
 */
export function formatRunTimestamp(dateStr: string | null | undefined): string {
  if (!dateStr) return '--';
  const date = new Date(dateStr);
  if (Number.isNaN(date.getTime())) return '--';
  return date.toLocaleString();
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
