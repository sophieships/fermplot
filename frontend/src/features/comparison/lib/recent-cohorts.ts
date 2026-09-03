import { z } from 'zod';

const STORAGE_KEY = 'fermplot.compare.recent-cohorts';

export const MAX_RECENT_COHORTS = 5;

const RecentCohortSchema = z.object({
  runIds: z.array(z.string().min(1)).min(1),
  metrics: z.array(z.string().min(1)).nullable(),
  preset: z.string().min(1),
  alignment: z.enum(['inoculation', 'induction', 'clock']),
  openedAt: z.number().int().nonnegative(),
  label: z.string().min(1),
});

const RecentCohortListSchema = z.array(RecentCohortSchema).max(MAX_RECENT_COHORTS);

export type RecentCohort = z.infer<typeof RecentCohortSchema>;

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
    // A private-mode browser throws on read.
    return [];
  }
}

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
    // Quota exceeded or storage refused: the list is a convenience, so the error is dropped.
  }
  return next;
}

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

export function cohortLabel(runNames: readonly string[]): string {
  if (runNames.length === 0) return 'Empty cohort';
  if (runNames.length === 1) return runNames[0];
  const [first, ...rest] = runNames;
  let shared = first;
  for (const name of rest) {
    let index = 0;
    while (index < shared.length && index < name.length && shared[index] === name[index])
      index += 1;
    shared = shared.slice(0, index);
  }
  // Cut back to a separator, never mid-token: `run_1001`…`run_1006` share "run_100", which names no run.
  const label = /[^a-z0-9]$/i.test(shared)
    ? shared.replace(/[^a-z0-9]+$/i, '')
    : shared.replace(/[a-z0-9]+$/i, '').replace(/[^a-z0-9]+$/i, '');
  return label.length >= 4 ? label : `${runNames.length} runs`;
}
