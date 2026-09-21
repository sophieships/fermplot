import type {
  RunComparisonMissingReason,
  RunComparisonResponse,
} from '@/lib/validation/runs.schema';
import { countLabel, pluralize } from '@/lib/count-label';

export type ComparisonExclusionReason = Exclude<
  RunComparisonMissingReason,
  'no_numeric_measurements'
>;

export interface ComparisonExclusionGroup {
  reason: ComparisonExclusionReason;
  runIds: string[];
  seriesCount: number;
}

const EXCLUSION_REASONS: ComparisonExclusionReason[] = [
  'missing_anchor',
  'missing_absolute_timestamps',
];

function isExclusion(reason: RunComparisonMissingReason): reason is ComparisonExclusionReason {
  return EXCLUSION_REASONS.includes(reason as ComparisonExclusionReason);
}

/** Series excluded from the aligned result, grouped by reason; a pair with no numeric rows is not one. */
export function comparisonExclusions(
  comparison: RunComparisonResponse
): ComparisonExclusionGroup[] {
  const groups = new Map<ComparisonExclusionReason, ComparisonExclusionGroup>();
  for (const entry of comparison.missing_series) {
    if (!isExclusion(entry.reason)) continue;
    const group = groups.get(entry.reason);
    if (!group) {
      groups.set(entry.reason, { reason: entry.reason, runIds: [entry.run_id], seriesCount: 1 });
      continue;
    }
    group.seriesCount += 1;
    if (!group.runIds.includes(entry.run_id)) group.runIds.push(entry.run_id);
  }
  return [...groups.values()];
}

export function exclusionSentence(
  group: ComparisonExclusionGroup,
  runNames: ReadonlyMap<string, string>,
  eventAnchor: string | null
): string {
  const names = group.runIds.map((runId) => runNames.get(runId) ?? runId).join(', ');
  const one = group.runIds.length === 1;
  if (group.reason === 'missing_anchor') {
    const anchor = eventAnchor ?? 'anchor';
    return `${names} ${one ? 'has' : 'have'} no ${anchor} event, so ${one ? 'it is' : 'they are'} left off this axis rather than drawn from another origin.`;
  }
  const series = countLabel(group.seriesCount, 'series', 'series');
  return `${names}: ${series} ${pluralize(group.seriesCount, 'has', 'have')} points with no absolute timestamp, so ${pluralize(group.seriesCount, 'it is', 'they are')} left off this axis.`;
}
