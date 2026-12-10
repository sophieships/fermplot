import { z } from 'zod';
import { countLabel } from '@/lib/count-label';
import { readStoredJson, signedInStorageKey, writeStoredJson } from '@/lib/storage';
import { CountSchema } from '@/lib/validation/common.schema';
import { ComparisonGroupSchema } from '@/lib/validation/runs.schema';
import { EventOccurrenceSchema } from '@/lib/validation/series.schema';
import { CompareAlignmentSchema } from './compare-alignment';

export const MAX_RECENT_COHORTS = 5;

const RecentCohortSchema = z.object({
  runIds: z.array(z.string().min(1)).min(1),
  metrics: z.array(z.string().min(1)).nullable(),
  preset: z.string().min(1),
  alignment: CompareAlignmentSchema,
  group: ComparisonGroupSchema.optional(),
  occurrence: EventOccurrenceSchema.optional(),
  openedAt: CountSchema,
  label: z.string().min(1),
  // Optional: rows stored before run names were kept still parse.
  runNames: z.array(z.string()).optional(),
});

const RecentCohortListSchema = z.array(RecentCohortSchema).max(MAX_RECENT_COHORTS);

export type RecentCohort = z.infer<typeof RecentCohortSchema>;

function cohortKey(cohort: Pick<RecentCohort, 'runIds'>): string {
  return [...cohort.runIds].sort().join(',');
}

function storageKey(scopeKey: string): string {
  return signedInStorageKey(scopeKey, 'compare.recent-cohorts');
}

export function readRecentCohorts(scopeKey: string): RecentCohort[] {
  const parsed = RecentCohortListSchema.safeParse(readStoredJson(storageKey(scopeKey)));
  return parsed.success ? parsed.data : [];
}

export function rememberCohort(scopeKey: string, cohort: RecentCohort): RecentCohort[] {
  const key = cohortKey(cohort);
  const next = [
    cohort,
    ...readRecentCohorts(scopeKey).filter((entry) => cohortKey(entry) !== key),
  ].slice(0, MAX_RECENT_COHORTS);
  writeStoredJson(storageKey(scopeKey), next);
  return next;
}

export function openedAgo(openedAt: number, now = Date.now()): string {
  const hours = Math.max(0, (now - openedAt) / 3_600_000);
  if (hours < 1) return 'opened just now';
  if (hours < 24) {
    const whole = Math.round(hours);
    return `opened ${countLabel(whole, 'hour')} ago`;
  }
  const days = Math.round(hours / 24);
  if (days < 14) return `opened ${countLabel(days, 'day')} ago`;
  const weeks = Math.round(days / 7);
  return `opened ${countLabel(weeks, 'week')} ago`;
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
  return label.length >= 4 ? label : countLabel(runNames.length, 'run');
}

/** The program every run shares, as the runs list prints it; otherwise the runs' shared name prefix. */
export function recentCohortLabel(
  runs: readonly { name: string; program?: string | null }[]
): string {
  const programs = new Set(runs.map((run) => run.program?.trim() ?? ''));
  const [program] = programs;
  if (programs.size === 1 && program) return program;
  return cohortLabel(runs.map((run) => run.name));
}
