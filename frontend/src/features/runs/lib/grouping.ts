import type { GroupingOption, RunView } from '../types';
import { experimentIdLabel } from './run-utils';

export interface GroupedRow {
  rowType: 'group' | 'data';
  groupName?: string;
  groupCount?: number;
  groupKey?: string;
  isExpanded?: boolean;
  data?: RunView;
  originalIndex?: number;
}

interface GroupConfig {
  keyPrefix: string;
  getKey: (run: RunView) => string;
  formatName?: (key: string) => string;
  sortKeys?: (keys: string[]) => string[];
}

function buildGroupedRows(
  runs: RunView[],
  expandedGroups: Set<string>,
  config: GroupConfig
): GroupedRow[] {
  const groups = new Map<string, RunView[]>();

  for (const run of runs) {
    const key = config.getKey(run);
    const existing = groups.get(key);
    if (existing) {
      existing.push(run);
    } else {
      groups.set(key, [run]);
    }
  }

  const keys = config.sortKeys
    ? config.sortKeys(Array.from(groups.keys()))
    : Array.from(groups.keys());

  const result: GroupedRow[] = [];

  for (const key of keys) {
    const groupRuns = groups.get(key)!;
    const groupKey = `${config.keyPrefix}-${key}`;
    const isExpanded = expandedGroups.has(groupKey);
    const groupName = config.formatName ? config.formatName(key) : key;

    result.push({
      rowType: 'group',
      groupName,
      groupCount: groupRuns.length,
      groupKey,
      isExpanded,
    });

    if (isExpanded) {
      groupRuns.forEach((run, index) => {
        result.push({ rowType: 'data', data: run, originalIndex: index });
      });
    }
  }

  return result;
}

const NO_EXPERIMENT_KEY = 'no-experiment';

const EMPTY_EXPERIMENT_NAMES: ReadonlyMap<string, string> = new Map();

export function groupByExperiment(
  runs: RunView[],
  expandedGroups: Set<string>,
  experimentNames: ReadonlyMap<string, string> = EMPTY_EXPERIMENT_NAMES
): GroupedRow[] {
  return buildGroupedRows(runs, expandedGroups, {
    keyPrefix: 'experiment',
    getKey: (run) => run.experimentId ?? NO_EXPERIMENT_KEY,
    formatName: (key) =>
      key === NO_EXPERIMENT_KEY
        ? 'No experiment'
        : (experimentNames.get(key) ?? experimentIdLabel(key)),
  });
}

const METADATA_GROUP_LABEL = {
  program: 'No program',
  site: 'No site',
} as const;

export function groupByMetadata(
  runs: RunView[],
  expandedGroups: Set<string>,
  field: 'program' | 'site'
): GroupedRow[] {
  const missing = METADATA_GROUP_LABEL[field];
  return buildGroupedRows(runs, expandedGroups, {
    keyPrefix: field,
    getKey: (run) => run[field] ?? missing,
    sortKeys: (keys) =>
      keys.sort((a, b) => {
        if (a === missing) return 1;
        if (b === missing) return -1;
        return a.localeCompare(b);
      }),
  });
}

export function groupData(
  runs: RunView[],
  groupBy: GroupingOption,
  expandedGroups: Set<string>,
  experimentNames?: ReadonlyMap<string, string>
): GroupedRow[] {
  switch (groupBy) {
    case 'experiment':
      return groupByExperiment(runs, expandedGroups, experimentNames);
    case 'program':
    case 'site':
      return groupByMetadata(runs, expandedGroups, groupBy);
    default:
      return runs.map((run, index) => ({
        rowType: 'data' as const,
        data: run,
        originalIndex: index,
      }));
  }
}

export function toggleGroupExpansion(expandedGroups: Set<string>, groupKey: string): Set<string> {
  const newSet = new Set(expandedGroups);
  if (newSet.has(groupKey)) {
    newSet.delete(groupKey);
  } else {
    newSet.add(groupKey);
  }
  return newSet;
}

export function expandAllGroups(groupedData: GroupedRow[]): Set<string> {
  return new Set(
    groupedData.filter((row) => row.rowType === 'group' && row.groupKey).map((row) => row.groupKey!)
  );
}

export function collapseAllGroups(): Set<string> {
  return new Set();
}
