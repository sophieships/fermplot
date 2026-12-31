import type { RunComparisonMissingReason, RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { countLabel, pluralize } from '@/lib/count-label';
import { humanizeCode } from '@/lib/status';

export type ComparisonExclusionReason = Exclude<
  RunComparisonMissingReason,
  'no_numeric_measurements'
>;

export interface ComparisonExclusionGroup {
  reason: ComparisonExclusionReason;
  runIds: string[];
  seriesCount: number;
  assayOnly: boolean;
}

const EXCLUSION_REASONS: ComparisonExclusionReason[] = [
  'missing_anchor',
  'missing_absolute_timestamps',
  'missing_relative_time',
];

function isExclusion(reason: RunComparisonMissingReason): reason is ComparisonExclusionReason {
  return EXCLUSION_REASONS.includes(reason as ComparisonExclusionReason);
}

/** Series excluded from the aligned result, grouped by reason; a pair with no numeric rows is not one. */
export function comparisonExclusions(
  comparison: Pick<RunComparisonResponse, 'missing_series'>
): ComparisonExclusionGroup[] {
  const groups = new Map<ComparisonExclusionReason, ComparisonExclusionGroup>();
  for (const entry of comparison.missing_series) {
    if (!isExclusion(entry.reason)) continue;
    const assay = entry.descriptor?.acquisition.source_kind === 'assay';
    const group = groups.get(entry.reason);
    if (!group) {
      groups.set(entry.reason, {
        reason: entry.reason,
        runIds: [entry.run_id],
        seriesCount: 1,
        assayOnly: assay,
      });
      continue;
    }
    group.seriesCount += 1;
    group.assayOnly &&= assay;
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
    const anchor = eventAnchor
      ? (humanizeCode(eventAnchor) || eventAnchor).toLowerCase()
      : 'anchor';
    return `${names} ${one ? 'has' : 'have'} no timed ${anchor} event and ${one ? 'is' : 'are'} off this axis.`;
  }
  const series = countLabel(group.seriesCount, 'series', 'series');
  const points = group.assayOnly ? 'samples' : 'points';
  const coordinate =
    group.reason === 'missing_relative_time' ? 'run-relative time' : 'absolute timestamp';
  return `${names}: ${series} ${pluralize(group.seriesCount, 'has', 'have')} ${points} with no ${coordinate}, so ${pluralize(group.seriesCount, 'it is', 'they are')} left off this axis.`;
}
