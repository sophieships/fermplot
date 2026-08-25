import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { GroupRow } from '../components/group-row';
import { RunsTable } from '../components/runs-table';
import {
  collapseAllGroups,
  expandAllGroups,
  groupByExperiment,
  groupByStatus,
  groupData,
  toggleGroupExpansion,
} from '../lib/grouping';
import { RunStatus, type RunView } from '../types';
import { dataRows, generateTestRuns, renderWithProviders } from './test-utils';

describe('Grouping Functionality', () => {
  let mockRuns: RunView[];
  let mockOnSelectionChange: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    // Generate runs with diverse properties for grouping
    mockRuns = generateTestRuns(12);
    // Override some properties to ensure diverse grouping
    mockRuns[0].experimentId = 'exp-a';
    mockRuns[1].experimentId = 'exp-a';
    mockRuns[2].experimentId = 'exp-b';
    mockRuns[3].experimentId = 'exp-b';
    mockRuns[7].status = RunStatus.RUNNING;
    mockRuns[8].status = RunStatus.COMPLETED;
    mockRuns[9].status = RunStatus.FAILED;

    mockOnSelectionChange = vi.fn();
  });

  describe('Group by Experiment', () => {
    it('should group runs by experiment id', async () => {
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 6)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="experiment"
        />
      );

      // Every group starts collapsed, so the table shows headers and no run rows at all.
      expect(screen.getAllByRole('button', { expanded: false }).length).toBeGreaterThan(0);
      expect(dataRows()).toHaveLength(0);

      // Test that grouping transformation works
      const expandedGroups = new Set<string>();
      const groupedData = groupByExperiment(mockRuns.slice(0, 6), expandedGroups);

      // Should have group headers for experiments
      const groupHeaders = groupedData.filter((row) => row.rowType === 'group');
      expect(groupHeaders.length).toBeGreaterThan(0);

      // Groups should be collapsed by default (no data rows visible)
      expect(groupedData.filter((row) => row.rowType === 'data')).toHaveLength(0);
    });

    // The grouped table is the only consumer of `experimentNames`, so this renders through
    // it: asserting on `groupByExperiment` alone would still pass if the table stopped
    // forwarding the map at all.
    it('renders resolved experiment names in the group headers', async () => {
      const named = 'ffffffff-1111-4222-8333-444444444444';
      const unnamed = 'aaaaaaaa-2222-4333-8444-555555555555';
      const runs = generateTestRuns(2);
      runs[0].experimentId = named;
      runs[1].experimentId = unnamed;

      renderWithProviders(
        <RunsTable
          runs={runs}
          onSelectionChange={mockOnSelectionChange}
          groupBy="experiment"
          experimentNames={new Map([[named, 'Glucose feed screen']])}
        />
      );

      expect(screen.getByText('Glucose feed screen')).toBeInTheDocument();
      expect(screen.getByText('aaaaaaaa')).toBeInTheDocument();
      expect(screen.queryByText(named)).toBeNull();
    });

    // The header used to print the group key, which is a UUID. It now prints the name when
    // the caller resolved one, and never the whole id.
    it('labels experiment headers with names and falls back to an id prefix', () => {
      const first = 'ffffffff-1111-4222-8333-444444444444';
      const second = 'aaaaaaaa-2222-4333-8444-555555555555';
      const runs = generateTestRuns(2);
      runs[0].experimentId = first;
      runs[1].experimentId = second;

      const headers = groupByExperiment(
        runs,
        new Set(),
        new Map([[first, 'Glucose feed screen']])
      ).filter((row) => row.rowType === 'group');

      expect(headers.map((header) => header.groupName)).toEqual([
        'Glucose feed screen',
        'aaaaaaaa',
      ]);
    });

    it('labels the runs that belong to no experiment in words', () => {
      const runs = generateTestRuns(1);
      runs[0].experimentId = undefined;

      const headers = groupByExperiment(runs, new Set()).filter((row) => row.rowType === 'group');

      expect(headers.map((header) => header.groupName)).toEqual(['No experiment']);
      expect(headers[0].groupKey).toBe('experiment-no-experiment');
    });

    it('should expand and collapse experiment groups', () => {
      const expandedGroups = new Set<string>();
      const testRuns = mockRuns.slice(0, 4);

      // Initially collapsed
      let groupedData = groupByExperiment(testRuns, expandedGroups);
      let dataRows = groupedData.filter((row) => row.rowType === 'data');
      expect(dataRows.length).toBe(0);

      // Expand first group
      const firstGroup = groupedData.find((row) => row.rowType === 'group');
      expect(firstGroup).toBeDefined();

      if (firstGroup?.groupKey) {
        const newExpandedGroups = toggleGroupExpansion(expandedGroups, firstGroup.groupKey);
        groupedData = groupByExperiment(testRuns, newExpandedGroups);
        dataRows = groupedData.filter((row) => row.rowType === 'data');
        expect(dataRows.length).toBeGreaterThan(0);
      }
    });
  });

  describe('Group by Status', () => {
    it('should group runs by status with correct ordering', () => {
      const expandedGroups = new Set<string>();
      const groupedData = groupByStatus(mockRuns, expandedGroups);

      // Should have group headers
      const groupHeaders = groupedData.filter((row) => row.rowType === 'group');
      expect(groupHeaders.length).toBeGreaterThan(0);

      // Status groups should be in priority order: running, completed, failed, aborted, pending
      const groupNames = groupHeaders.map((group) => group.groupName?.toLowerCase());
      const expectedOrder = ['running', 'completed', 'failed', 'aborted', 'pending'];

      // Check that the order follows the expected priority (at least for present statuses)
      let lastIndex = -1;
      groupNames.forEach((name) => {
        if (name) {
          const currentIndex = expectedOrder.indexOf(name);
          if (currentIndex !== -1) {
            expect(currentIndex).toBeGreaterThanOrEqual(lastIndex);
            lastIndex = currentIndex;
          }
        }
      });
    });

    it('should handle status capitalization correctly', () => {
      const expandedGroups = new Set<string>();
      const groupedData = groupByStatus(mockRuns, expandedGroups);

      const groupHeaders = groupedData.filter((row) => row.rowType === 'group');

      // Status names should be capitalized
      groupHeaders.forEach((group) => {
        expect(group.groupName).toBeDefined();
        if (group.groupName) {
          expect(group.groupName[0]).toBe(group.groupName[0].toUpperCase());
        }
      });
    });
  });

  describe('Group Data Main Function', () => {
    it('should handle all grouping options correctly', () => {
      const expandedGroups = new Set<string>();
      const testRuns = mockRuns.slice(0, 6);

      // Test no grouping
      let result = groupData(testRuns, 'none', expandedGroups);
      expect(result.every((row) => row.rowType === 'data')).toBe(true);
      expect(result.length).toBe(6);

      // Test experiment grouping
      result = groupData(testRuns, 'experiment', expandedGroups);
      expect(result.some((row) => row.rowType === 'group')).toBe(true);

      // Test status grouping
      result = groupData(testRuns, 'status', expandedGroups);
      expect(result.some((row) => row.rowType === 'group')).toBe(true);
    });

    it('should preserve original index for data rows', () => {
      const expandedGroups = new Set<string>();
      const testRuns = mockRuns.slice(0, 3);

      const result = groupData(testRuns, 'none', expandedGroups);

      result.forEach((row, index) => {
        expect(row.originalIndex).toBe(index);
      });
    });
  });

  describe('Group Expansion Utilities', () => {
    it('should toggle group expansion correctly', () => {
      const expandedGroups = new Set(['group1', 'group2']);

      // Toggle existing group (should remove)
      let result = toggleGroupExpansion(expandedGroups, 'group1');
      expect(result.has('group1')).toBe(false);
      expect(result.has('group2')).toBe(true);

      // Toggle non-existing group (should add)
      result = toggleGroupExpansion(expandedGroups, 'group3');
      expect(result.has('group3')).toBe(true);
      expect(result.has('group1')).toBe(true);
      expect(result.has('group2')).toBe(true);
    });

    it('should expand all groups correctly', () => {
      const testRuns = mockRuns.slice(0, 6);
      const groupedData = groupData(testRuns, 'experiment', new Set());

      const allExpanded = expandAllGroups(groupedData);

      // Should contain all group keys
      const groupKeys = groupedData
        .filter((row) => row.rowType === 'group')
        .map((row) => row.groupKey)
        .filter((key) => key !== undefined);

      groupKeys.forEach((key) => {
        if (key) {
          expect(allExpanded.has(key)).toBe(true);
        }
      });
    });

    it('should collapse all groups correctly', () => {
      const result = collapseAllGroups();
      expect(result.size).toBe(0);
    });
  });

  describe('Group Row Component', () => {
    function renderGroupRow(overrides: Partial<Parameters<typeof GroupRow>[0]> = {}) {
      const onToggle = vi.fn();
      renderWithProviders(
        <table>
          <tbody id="group-region">
            <GroupRow
              groupKey="test-group"
              groupName="Test Group"
              groupCount={5}
              isExpanded={false}
              controls="group-region"
              columnCount={10}
              onToggle={onToggle}
              {...overrides}
            />
          </tbody>
        </table>
      );
      return { onToggle };
    }

    it('should render group header with correct information', () => {
      renderGroupRow();

      expect(screen.getByText('Test Group')).toBeInTheDocument();
      expect(screen.getByText('5 runs')).toBeInTheDocument();
    });

    it('spans the whole row from a single cell', () => {
      renderGroupRow();

      expect(screen.getByRole('cell')).toHaveAttribute('colspan', '10');
    });

    it('should call toggle function when clicked', async () => {
      const user = userEvent.setup();
      const { onToggle } = renderGroupRow({ groupCount: 3 });

      await user.click(screen.getByRole('button'));

      expect(onToggle).toHaveBeenCalledWith('test-group');
    });

    // The renderer this replaces put a bare <button> inside a `gridcell` with no expanded
    // state at all, so a screen reader announced a control and could not say what it did.
    it('announces its expansion state and the rows it controls', () => {
      const { unmount } = renderWithProviders(
        <table>
          <tbody id="collapsed-region">
            <GroupRow
              groupKey="collapsed"
              groupName="Collapsed Group"
              groupCount={2}
              isExpanded={false}
              controls="collapsed-region"
              columnCount={10}
              onToggle={vi.fn()}
            />
          </tbody>
        </table>
      );

      const collapsed = screen.getByRole('button');
      expect(collapsed).toHaveAttribute('aria-expanded', 'false');
      expect(collapsed).toHaveAttribute('aria-controls', 'collapsed-region');
      unmount();

      renderGroupRow({ isExpanded: true });
      expect(screen.getByRole('button')).toHaveAttribute('aria-expanded', 'true');
    });

    it('says "run" for a group of one', () => {
      renderGroupRow({ groupCount: 1 });
      expect(screen.getByText('1 run')).toBeInTheDocument();
    });
  });

  describe('Grouping with Table Integration', () => {
    it('expands and collapses a group from the keyboard', async () => {
      const user = userEvent.setup();
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 8)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="experiment"
        />
      );

      const [firstGroup] = screen.getAllByRole('button', { expanded: false });
      firstGroup.focus();
      await user.keyboard('{Enter}');

      expect(firstGroup).toHaveAttribute('aria-expanded', 'true');
      const revealed = dataRows();
      expect(revealed.length).toBeGreaterThan(0);
      // The rows it revealed live in the region it names, which is what makes the
      // `aria-controls` claim true rather than decorative.
      const region = document.getElementById(firstGroup.getAttribute('aria-controls') ?? '');
      expect(region).not.toBeNull();
      for (const row of revealed) expect(region).toContainElement(row);

      await user.keyboard('{Enter}');
      expect(firstGroup).toHaveAttribute('aria-expanded', 'false');
      expect(dataRows()).toHaveLength(0);
    });

    it('should maintain selection within groups', async () => {
      const user = userEvent.setup();
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 6)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="status"
        />
      );

      const [firstGroup] = screen.getAllByRole('button', { expanded: false });
      await user.click(firstGroup);

      const [firstRow] = dataRows();
      await user.click(within(firstRow).getByRole('checkbox'));

      expect(mockOnSelectionChange).toHaveBeenCalledOnce();
      expect([...mockOnSelectionChange.mock.calls[0][0]]).toHaveLength(1);
    });
  });

  describe('Grouping Performance', () => {
    it('should handle grouping large datasets efficiently', () => {
      const largeDataset = generateTestRuns(1000);
      const expandedGroups = new Set<string>();

      const startTime = performance.now();
      const groupedData = groupData(largeDataset, 'experiment', expandedGroups);
      const endTime = performance.now();

      const processingTime = endTime - startTime;

      // Should process within reasonable time (less than 100ms)
      expect(processingTime).toBeLessThan(100);

      // Should produce valid grouped structure
      expect(groupedData.length).toBeGreaterThan(0);
      expect(groupedData.some((row) => row.rowType === 'group')).toBe(true);
    });
  });

  describe('Grouping Edge Cases', () => {
    it('should handle empty dataset', () => {
      const expandedGroups = new Set<string>();
      const result = groupData([], 'experiment', expandedGroups);

      expect(result).toEqual([]);
    });

    it('should handle single item dataset', () => {
      const singleRun = generateTestRuns(1);
      const expandedGroups = new Set<string>();

      // Test with no grouping
      let result = groupData(singleRun, 'none', expandedGroups);
      expect(result.length).toBe(1);
      expect(result[0].rowType).toBe('data');

      // Test with grouping
      result = groupData(singleRun, 'experiment', expandedGroups);
      expect(result.length).toBe(1); // One group header, no data rows (collapsed)
      expect(result[0].rowType).toBe('group');
    });

    it('should handle runs with same grouping values', () => {
      const identicalRuns = generateTestRuns(3);
      // Make all runs have the same experiment
      identicalRuns.forEach((run) => {
        run.experimentId = 'same-experiment';
      });

      const expandedGroups = new Set<string>();
      const result = groupData(identicalRuns, 'experiment', expandedGroups);

      // Should have one group header
      const groupHeaders = result.filter((row) => row.rowType === 'group');
      expect(groupHeaders.length).toBe(1);
      expect(groupHeaders[0].groupCount).toBe(3);
    });
  });

  describe('Switching grouping modes', () => {
    it('replaces the flat rows with group headers, and back', () => {
      const { rerender } = renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 6)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      expect(dataRows()).toHaveLength(6);
      expect(screen.queryAllByRole('button', { expanded: false })).toHaveLength(0);

      rerender(
        <RunsTable
          runs={mockRuns.slice(0, 6)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="experiment"
        />
      );

      expect(dataRows()).toHaveLength(0);
      // exp-a, exp-b and the two runs the beforeEach left on their generated experiments.
      expect(screen.getAllByRole('button', { expanded: false })).toHaveLength(4);
    });
  });
});
