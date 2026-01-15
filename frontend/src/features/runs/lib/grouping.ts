import type { GroupingOption, Run } from '../types';

export interface GroupedRow {
  rowType: 'group' | 'data';
  groupName?: string;
  groupCount?: number;
  groupKey?: string;
  isExpanded?: boolean;
  data?: Run;
  originalIndex?: number;
}

interface GroupConfig {
  keyPrefix: string;
  getKey: (run: Run) => string;
  formatName?: (key: string) => string;
  sortKeys?: (keys: string[]) => string[];
}

function buildGroupedRows(
  runs: Run[],
  expandedGroups: Set<string>,
  config: GroupConfig
): GroupedRow[] {
  const groups = new Map<string, Run[]>();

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

export function groupByExperiment(runs: Run[], expandedGroups: Set<string>): GroupedRow[] {
  return buildGroupedRows(runs, expandedGroups, {
    keyPrefix: 'experiment',
    getKey: (run) => run.experimentName,
  });
}

export function groupByCellLine(runs: Run[], expandedGroups: Set<string>): GroupedRow[] {
  return buildGroupedRows(runs, expandedGroups, {
    keyPrefix: 'cellLine',
    getKey: (run) => run.cellLine,
  });
}

const STATUS_ORDER = ['running', 'completed', 'failed', 'aborted', 'pending'];

export function groupByStatus(runs: Run[], expandedGroups: Set<string>): GroupedRow[] {
  return buildGroupedRows(runs, expandedGroups, {
    keyPrefix: 'status',
    getKey: (run) => run.status,
    formatName: (key) => key.charAt(0).toUpperCase() + key.slice(1),
    sortKeys: (keys) =>
      keys.sort((a, b) => {
        const aIndex = STATUS_ORDER.indexOf(a);
        const bIndex = STATUS_ORDER.indexOf(b);
        return (aIndex === -1 ? 999 : aIndex) - (bIndex === -1 ? 999 : bIndex);
      }),
  });
}

export function groupData(
  runs: Run[],
  groupBy: GroupingOption,
  expandedGroups: Set<string>
): GroupedRow[] {
  switch (groupBy) {
    case 'experiment':
      return groupByExperiment(runs, expandedGroups);
    case 'cellLine':
      return groupByCellLine(runs, expandedGroups);
    case 'status':
      return groupByStatus(runs, expandedGroups);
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
