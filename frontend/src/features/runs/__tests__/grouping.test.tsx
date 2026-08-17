import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { GroupHeaderRenderer } from '../components/group-header-renderer';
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
import { createMockCellRendererParams, generateTestRuns, renderWithProviders } from './test-utils';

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

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      // Should contain both group headers and data rows
      const gridContent = screen.getByTestId('grid-content');
      expect(gridContent).toBeInTheDocument();

      // Test that grouping transformation works
      const expandedGroups = new Set<string>();
      const groupedData = groupByExperiment(mockRuns.slice(0, 6), expandedGroups);

      // Should have group headers for experiments
      const groupHeaders = groupedData.filter((row) => row.rowType === 'group');
      expect(groupHeaders.length).toBeGreaterThan(0);

      // Groups should be collapsed by default (no data rows visible)
      const dataRows = groupedData.filter((row) => row.rowType === 'data');
      expect(dataRows.length).toBe(0);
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

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });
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

  describe('Group Header Component', () => {
    it('should render group header with correct information', () => {
      const mockOnToggleGroup = vi.fn();
      const groupData = {
        rowType: 'group' as const,
        groupName: 'Test Group',
        groupCount: 5,
        groupKey: 'test-group',
        isExpanded: false,
      };

      const props = createMockCellRendererParams(groupData, { onToggleGroup: mockOnToggleGroup });
      renderWithProviders(<GroupHeaderRenderer {...props} />);

      expect(screen.getByText('Test Group')).toBeInTheDocument();
      expect(screen.getByText('5 runs')).toBeInTheDocument();
    });

    it('should call toggle function when clicked', async () => {
      const user = userEvent.setup();
      const mockOnToggleGroup = vi.fn();
      const groupData = {
        rowType: 'group' as const,
        groupName: 'Test Group',
        groupCount: 3,
        groupKey: 'test-group',
        isExpanded: false,
      };

      const props = createMockCellRendererParams(groupData, { onToggleGroup: mockOnToggleGroup });
      renderWithProviders(<GroupHeaderRenderer {...props} />);

      const groupHeader = screen.getByRole('button');
      await user.click(groupHeader);

      expect(mockOnToggleGroup).toHaveBeenCalledWith('test-group');
    });

    it('should show correct expansion state', () => {
      const mockOnToggleGroup = vi.fn();

      // Test collapsed state
      const collapsedGroup = {
        rowType: 'group' as const,
        groupName: 'Collapsed Group',
        groupCount: 2,
        groupKey: 'collapsed',
        isExpanded: false,
      };

      const collapsedProps = createMockCellRendererParams(collapsedGroup, {
        onToggleGroup: mockOnToggleGroup,
      });
      const { rerender } = renderWithProviders(<GroupHeaderRenderer {...collapsedProps} />);

      // Should show collapsed indicator (chevron right or similar)
      expect(screen.getByRole('button')).toBeInTheDocument();

      // Test expanded state
      const expandedGroup = {
        ...collapsedGroup,
        isExpanded: true,
      };

      const expandedProps = createMockCellRendererParams(expandedGroup, {
        onToggleGroup: mockOnToggleGroup,
      });
      rerender(<GroupHeaderRenderer {...expandedProps} />);

      expect(screen.getByRole('button')).toBeInTheDocument();
    });
  });

  describe('Grouping with Table Integration', () => {
    it('should render grouped table with expand/collapse functionality', async () => {
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 8)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="experiment"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      // Table should render with grouped data
      const gridContent = screen.getByTestId('grid-content');
      expect(gridContent).toBeInTheDocument();
    });

    it('should maintain selection within groups', async () => {
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 6)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="status"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      // Should have checkboxes for data rows but not group headers
      const checkboxes = screen.getAllByRole('checkbox');
      expect(checkboxes.length).toBeGreaterThan(0);

      // Selection should work for visible data rows
      if (checkboxes.length > 1) {
        const dataCheckbox = checkboxes.find((cb) =>
          cb.getAttribute('data-testid')?.includes('row-checkbox')
        );

        if (dataCheckbox) {
          await userEvent.setup().click(dataCheckbox);
          await waitFor(() => {
            expect(mockOnSelectionChange).toHaveBeenCalled();
          });
        }
      }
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

  describe('Auto-sizing Integration', () => {
    it('should handle column auto-sizing with grouping changes', async () => {
      const { rerender } = renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 6)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      // Change grouping mode
      rerender(
        <RunsTable
          runs={mockRuns.slice(0, 6)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="experiment"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      // Table should re-render successfully with new grouping
      expect(screen.getByTestId('grid-content')).toBeInTheDocument();
    });
  });
});
