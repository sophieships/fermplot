import { Run, GroupingOption } from '../types';

// Interface for rows in the grouped display
export interface GroupedRow {
  rowType: 'group' | 'data';
  groupName?: string;
  groupCount?: number;
  groupKey?: string;
  isExpanded?: boolean;
  data?: Run;
  originalIndex?: number; // For tracking original position
}

// Group data by experiment
export function groupByExperiment(runs: Run[], expandedGroups: Set<string>): GroupedRow[] {
  const groups = new Map<string, Run[]>();

  // Group runs by experiment
  runs.forEach(run => {
    const key = run.experimentName;
    if (!groups.has(key)) {
      groups.set(key, []);
    }
    groups.get(key)!.push(run);
  });

  // Convert to flat array with group headers
  const result: GroupedRow[] = [];

  for (const [experimentName, groupRuns] of groups.entries()) {
    const groupKey = `experiment-${experimentName}`;
    const isExpanded = expandedGroups.has(groupKey);

    // Add group header
    result.push({
      rowType: 'group',
      groupName: experimentName,
      groupCount: groupRuns.length,
      groupKey,
      isExpanded
    });

    // Add data rows if expanded
    if (isExpanded) {
      groupRuns.forEach((run, index) => {
        result.push({
          rowType: 'data',
          data: run,
          originalIndex: index
        });
      });
    }
  }

  return result;
}

// Group data by cell line
export function groupByCellLine(runs: Run[], expandedGroups: Set<string>): GroupedRow[] {
  const groups = new Map<string, Run[]>();

  // Group runs by cell line
  runs.forEach(run => {
    const key = run.cellLine;
    if (!groups.has(key)) {
      groups.set(key, []);
    }
    groups.get(key)!.push(run);
  });

  // Convert to flat array with group headers
  const result: GroupedRow[] = [];

  for (const [cellLine, groupRuns] of groups.entries()) {
    const groupKey = `cellLine-${cellLine}`;
    const isExpanded = expandedGroups.has(groupKey);

    // Add group header
    result.push({
      rowType: 'group',
      groupName: cellLine,
      groupCount: groupRuns.length,
      groupKey,
      isExpanded
    });

    // Add data rows if expanded
    if (isExpanded) {
      groupRuns.forEach((run, index) => {
        result.push({
          rowType: 'data',
          data: run,
          originalIndex: index
        });
      });
    }
  }

  return result;
}

// Group data by status
export function groupByStatus(runs: Run[], expandedGroups: Set<string>): GroupedRow[] {
  const groups = new Map<string, Run[]>();

  // Group runs by status
  runs.forEach(run => {
    const key = run.status;
    if (!groups.has(key)) {
      groups.set(key, []);
    }
    groups.get(key)!.push(run);
  });

  // Convert to flat array with group headers
  const result: GroupedRow[] = [];

  // Sort groups by status priority for better UX
  const statusOrder = ['running', 'completed', 'failed', 'aborted', 'pending'];
  const sortedKeys = Array.from(groups.keys()).sort((a, b) => {
    const aIndex = statusOrder.indexOf(a);
    const bIndex = statusOrder.indexOf(b);
    return (aIndex === -1 ? 999 : aIndex) - (bIndex === -1 ? 999 : bIndex);
  });

  for (const status of sortedKeys) {
    const groupRuns = groups.get(status)!;
    const groupKey = `status-${status}`;
    const isExpanded = expandedGroups.has(groupKey);

    // Add group header
    result.push({
      rowType: 'group',
      groupName: status.charAt(0).toUpperCase() + status.slice(1),
      groupCount: groupRuns.length,
      groupKey,
      isExpanded
    });

    // Add data rows if expanded
    if (isExpanded) {
      groupRuns.forEach((run, index) => {
        result.push({
          rowType: 'data',
          data: run,
          originalIndex: index
        });
      });
    }
  }

  return result;
}

// Main grouping function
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
    case 'none':
    default:
      // Return data rows without grouping
      return runs.map((run, index) => ({
        rowType: 'data' as const,
        data: run,
        originalIndex: index
      }));
  }
}

// Helper function to toggle group expansion
export function toggleGroupExpansion(
  expandedGroups: Set<string>,
  groupKey: string
): Set<string> {
  const newSet = new Set(expandedGroups);
  if (newSet.has(groupKey)) {
    newSet.delete(groupKey);
  } else {
    newSet.add(groupKey);
  }
  return newSet;
}

// Helper function to expand all groups
export function expandAllGroups(groupedData: GroupedRow[]): Set<string> {
  return new Set(
    groupedData
      .filter(row => row.rowType === 'group' && row.groupKey)
      .map(row => row.groupKey!)
  );
}

// Helper function to collapse all groups
export function collapseAllGroups(): Set<string> {
  return new Set();
}