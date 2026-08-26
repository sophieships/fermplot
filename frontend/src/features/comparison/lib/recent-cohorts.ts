import { z } from 'zod';

/**
 * The cohorts this browser opened recently, so the empty state has a way back in.
 *
 * The design's empty state restores **runs, metrics and alignment together**, and URL
 * history cannot do that: `history` exposes a length and nothing else, so a page can
 * neither read the entries behind it nor tell a Compare URL from any other. Three things
 * restored as one therefore needs somewhere to write them down.
 *
 * `localStorage`, scoped to this browser, capped at five, holding only run ids and the
 * reader's own view settings — no measurement, no name the reader did not already have on
 * screen. It is a convenience, so every read is total: a corrupt or foreign value is
 * dropped rather than repaired, and the empty state simply shows no recent cohorts.
 */

const STORAGE_KEY = 'fermplot.compare.recent-cohorts';

/** Five: enough to hold a session's work, short enough that the list is still scannable. */
export const MAX_RECENT_COHORTS = 5;

const RecentCohortSchema = z.object({
  runIds: z.array(z.string().min(1)).min(1),
  /** Null when the cohort was following a preset rather than a hand-picked set. */
  metrics: z.array(z.string().min(1)).nullable(),
  preset: z.string().min(1),
  alignment: z.enum(['inoculation', 'induction', 'clock']),
  /** Epoch ms, for "opened 2 days ago" and for the order the list is in. */
  openedAt: z.number().int().nonnegative(),
  /** What the row is called: the runs' shared experiment, or a count. */
  label: z.string().min(1),
});

const RecentCohortListSchema = z.array(RecentCohortSchema).max(MAX_RECENT_COHORTS);

export type RecentCohort = z.infer<typeof RecentCohortSchema>;

/** A cohort's identity for de-duplication: the same runs reopened is the same row. */
function cohortKey(cohort: Pick<RecentCohort, 'runIds'>): string {
  return [...cohort.runIds].sort().join(',');
}

export function readRecentCohorts(): RecentCohort[] {
  if (typeof window === 'undefined') return [];
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = RecentCohortListSchema.safeParse(JSON.parse(raw));
    return parsed.success ? parsed.data : [];
  } catch {
    // A private-mode browser throws on read; there is nothing to report and nothing to do.
    return [];
  }
}

/** Record a cohort, newest first, and answer with the list as it now stands. */
export function rememberCohort(cohort: RecentCohort): RecentCohort[] {
  const key = cohortKey(cohort);
  const next = [cohort, ...readRecentCohorts().filter((entry) => cohortKey(entry) !== key)].slice(
    0,
    MAX_RECENT_COHORTS
  );
  if (typeof window === 'undefined') return next;
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  } catch {
    // Quota, or a browser that refuses storage. The list is a convenience; losing it is
    // not worth an error the reader can do nothing about.
  }
  return next;
}

/** How long ago a cohort was opened, in the words the design's rows use. */
export function openedAgo(openedAt: number, now = Date.now()): string {
  const hours = Math.max(0, (now - openedAt) / 3_600_000);
  if (hours < 1) return 'opened just now';
  if (hours < 24) {
    const whole = Math.round(hours);
    return `opened ${whole} hour${whole === 1 ? '' : 's'} ago`;
  }
  const days = Math.round(hours / 24);
  if (days < 14) return `opened ${days} day${days === 1 ? '' : 's'} ago`;
  const weeks = Math.round(days / 7);
  return `opened ${weeks} week${weeks === 1 ? '' : 's'} ago`;
}

/**
 * What a saved cohort is called: the name its runs share.
 *
 * Just the name — the row prints the run count beside it, and a label that also carried
 * one read "run_100 · 6 runs   6 runs".
 */
export function cohortLabel(runNames: readonly string[]): string {
  if (runNames.length === 0) return 'Empty cohort';
  if (runNames.length === 1) return runNames[0];
  // A shared prefix down to the last separator is the experiment the runs belong to,
  // which is the name a reader would give the cohort themselves.
  const [first, ...rest] = runNames;
  let shared = first;
  for (const name of rest) {
    let index = 0;
    while (index < shared.length && index < name.length && shared[index] === name[index])
      index += 1;
    shared = shared.slice(0, index);
  }
  // Cut back to a separator, never mid-token. `run_1001`…`run_1006` share the characters
  // "run_100", and a cohort labelled that is named after a number no run in it has.
  const label = /[^a-z0-9]$/i.test(shared)
    ? // The prefix already ends at a boundary, so every name shares the whole token
      // before it: only the separator itself has to go.
      shared.replace(/[^a-z0-9]+$/i, '')
    : shared.replace(/[a-z0-9]+$/i, '').replace(/[^a-z0-9]+$/i, '');
  return label.length >= 4 ? label : `${runNames.length} runs`;
}
