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
