import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { type RunsSort, RunsTable } from '../components/runs-table';
import { SelectionToolbar } from '../components/selection-toolbar';
import { useRunsSelection } from '../hooks/use-runs-selection';
import { RunStatus, type RunsFilterState, type RunView } from '../types';
import { dataRows, generateTestRuns, renderWithProviders, runCheckbox } from './test-utils';

const EMPTY_FILTERS: RunsFilterState = {
  status: 'all',
  searchQuery: '',
  program: '',
  site: '',
  modelKey: '',
  anomalyProfile: '',
  tag: '',
};

describe('Integration Tests', () => {
  let mockRuns: RunView[];

  beforeEach(() => {
    mockRuns = generateTestRuns(100);

    const statuses = [RunStatus.COMPLETED, RunStatus.RUNNING, RunStatus.FAILED, RunStatus.PENDING];

    mockRuns.forEach((run, index) => {
      run.status = statuses[index % 4];

      if (index < 33) {
        run.experimentId = 'exp-a';
      } else if (index < 66) {
        run.experimentId = 'exp-b';
      } else {
        run.experimentId = 'exp-c';
      }
    });
  });

  describe('Complete User Workflows', () => {
    it('should handle Filter → Group → Select → Export workflow', async () => {
      const user = userEvent.setup();

      function IntegratedRunsInterface() {
        // Mock filtering logic without router dependency
        const [filters, setFilters] = React.useState<RunsFilterState>(EMPTY_FILTERS);

        const filteredRuns = React.useMemo(() => {
          return mockRuns.filter((run) => {
            if (filters.status !== 'all' && run.status !== filters.status) return false;
            if (filters.searchQuery && !run.name.includes(filters.searchQuery)) return false;
            return true;
          });
        }, [filters]);

        const updateFilters = (newFilters: Partial<RunsFilterState>) => {
          setFilters((prev) => ({ ...prev, ...newFilters }));
        };

        const { selectedRunIds, updateSelection, clearSelection, selectionCount, selectedRuns } =
          useRunsSelection(filteredRuns);

        const [groupBy, setGroupBy] = React.useState<'none' | 'experiment' | 'status'>('none');
        const [exported, setExported] = React.useState<string[]>([]);

        const handleExport = () => setExported(selectedRuns.map((run) => run.name));

        return (
          <div>
            <button
              type="button"
              onClick={() => updateFilters({ status: RunStatus.COMPLETED })}
            >
              Filter Completed
            </button>
            <button type="button" onClick={() => setGroupBy('experiment')}>
              Group by Experiment
            </button>
            <button type="button" onClick={() => setGroupBy('none')}>
              No Grouping
            </button>
            <output data-testid="filtered-count">{filteredRuns.length}</output>
            <output data-testid="exported">{exported.join(',')}</output>

            <SelectionToolbar
              selectedCount={selectionCount}
              onClearSelection={clearSelection}
              onExport={handleExport}
            />

            <RunsTable
              runs={filteredRuns}
              selectedRunIds={selectedRunIds}
              onSelectionChange={updateSelection}
              groupBy={groupBy}
            />
          </div>
        );
      }

      renderWithProviders(<IntegratedRunsInterface />);

      // 1. Everything, ungrouped.
      expect(screen.getByTestId('filtered-count')).toHaveTextContent('100');
      expect(dataRows()).toHaveLength(100);

      // 2. Filter down to the completed runs.
      await user.click(screen.getByRole('button', { name: 'Filter Completed' }));
      expect(screen.getByTestId('filtered-count')).toHaveTextContent('25');
      expect(dataRows()).toHaveLength(25);

      // 3. Group them: the rows fold away behind collapsed headers.
      await user.click(screen.getByRole('button', { name: 'Group by Experiment' }));
      expect(dataRows()).toHaveLength(0);
      expect(screen.getAllByRole('button', { expanded: false })).toHaveLength(3);

      // 4. Back to a flat list, and select two runs.
      await user.click(screen.getByRole('button', { name: 'No Grouping' }));
      await user.click(runCheckbox('BPR-2024-001'));
      await user.click(runCheckbox('BPR-2024-005'));
      expect(screen.getByText('2 runs selected')).toBeInTheDocument();

      // 5. Export exports the selection, not the page.
      await user.click(screen.getByRole('button', { name: /export csv/i }));
      expect(screen.getByTestId('exported')).toHaveTextContent('BPR-2024-001,BPR-2024-005');
    });
  });

  describe('Sorting', () => {
    function SortableTable() {
      const [sort, setSort] = React.useState<RunsSort>(null);
      return (
        <div>
          <output data-testid="sort">{sort ? `${sort.field}:${sort.order}` : 'default'}</output>
          <RunsTable
            runs={mockRuns.slice(0, 3)}
            onSelectionChange={vi.fn()}
            groupBy="none"
            sort={sort}
            onSortChange={setSort}
          />
        </div>
      );
    }

    it('cycles a column ascending, descending, then back to the default order', async () => {
      const user = userEvent.setup();
      renderWithProviders(<SortableTable />);

      const header = () => screen.getByRole('columnheader', { name: /Start Time/ });
      expect(header()).toHaveAttribute('aria-sort', 'none');

      await user.click(screen.getByRole('button', { name: 'Start Time' }));
      expect(screen.getByTestId('sort')).toHaveTextContent('start_time:asc');
      expect(header()).toHaveAttribute('aria-sort', 'ascending');

      await user.click(screen.getByRole('button', { name: 'Start Time' }));
      expect(screen.getByTestId('sort')).toHaveTextContent('start_time:desc');
      expect(header()).toHaveAttribute('aria-sort', 'descending');

      await user.click(screen.getByRole('button', { name: 'Start Time' }));
      expect(screen.getByTestId('sort')).toHaveTextContent('default');
      expect(header()).toHaveAttribute('aria-sort', 'none');
    });

    it('sorts by one column at a time', async () => {
      const user = userEvent.setup();
      renderWithProviders(<SortableTable />);

      await user.click(screen.getByRole('button', { name: 'Name' }));
      await user.click(screen.getByRole('button', { name: 'Duration' }));

      expect(screen.getByTestId('sort')).toHaveTextContent('duration_hours:asc');
      expect(screen.getByRole('columnheader', { name: /Name/ })).toHaveAttribute(
        'aria-sort',
        'none'
      );
      expect(screen.getByRole('columnheader', { name: /Duration/ })).toHaveAttribute(
        'aria-sort',
        'ascending'
      );
    });

    it('shows plain headers when there is nowhere to record a sort', () => {
      renderWithProviders(
        <RunsTable runs={mockRuns.slice(0, 3)} onSelectionChange={vi.fn()} groupBy="none" />
      );

      expect(screen.queryByRole('button', { name: 'Start Time' })).toBeNull();
      expect(screen.getByRole('columnheader', { name: /Start Time/ })).not.toHaveAttribute(
        'aria-sort'
      );
    });

    // Server-side sorting is the point (#560): the table holds one page, so reordering
    // the rows it already has could never surface the oldest run in the workspace.
    it('never reorders the rows it was given', async () => {
      const user = userEvent.setup();
      renderWithProviders(<SortableTable />);

      await user.click(screen.getByRole('button', { name: 'Name' }));

      expect(dataRows().map((row) => row.id)).toEqual([
        'runs-row-test-run-1',
        'runs-row-test-run-2',
        'runs-row-test-run-3',
      ]);
    });
  });

  describe('Accessibility Features', () => {
    it('is a labelled data table with scoped column headers', () => {
      renderWithProviders(
        <RunsTable runs={mockRuns.slice(0, 5)} onSelectionChange={vi.fn()} groupBy="none" />
      );

      expect(screen.getByRole('table', { name: 'Run library' })).toBeInTheDocument();
      expect(screen.queryByRole('grid')).toBeNull();
      for (const header of screen.getAllByRole('columnheader')) {
        expect(header).toHaveAttribute('scope', 'col');
      }
    });

    it('names every checkbox after what it selects', () => {
      renderWithProviders(
        <RunsTable runs={mockRuns.slice(0, 5)} onSelectionChange={vi.fn()} groupBy="none" />
      );

      const checkboxes = screen.getAllByRole('checkbox');
      expect(checkboxes).toHaveLength(6); // five rows plus the header
      for (const checkbox of checkboxes) {
        expect(checkbox).toHaveAccessibleName();
      }
    });

    it('keeps a run link out of a button, and a button out of a cell', () => {
      renderWithProviders(
        <RunsTable runs={mockRuns.slice(0, 3)} onSelectionChange={vi.fn()} groupBy="none" />
      );

      const [row] = dataRows();
      expect(within(row).queryAllByRole('button')).toHaveLength(0);
      expect(within(row).getByRole('link')).toBeInTheDocument();
    });
  });

  describe('Layout', () => {
    // What this can check is the containment contract, not the containment: happy-dom
    // runs no layout, so `scrollWidth`, `clientHeight` and a sticky offset are all 0 here.
    // The measurement that proves it -- the page not scrolling sideways at 1024 and 1440,
    // the header holding its place after the container scrolls -- is the browser pass on
    // the PR.
    it('sizes the table inside its own scrollport', () => {
      renderWithProviders(
        <RunsTable runs={mockRuns.slice(0, 3)} onSelectionChange={vi.fn()} groupBy="none" />
      );

      const table = screen.getByRole('table');
      // Fixed layout plus a minimum width: the columns keep the widths the model gives
      // them, and the overflow that creates has to land somewhere.
      expect(table).toHaveClass('table-fixed');
      expect(Number.parseInt(table.style.minWidth, 10)).toBeGreaterThan(0);

      // Somewhere is the container, which scrolls in both axes and takes the height the
      // page gives it -- the header sticks against this box, so it has to be the thing
      // that scrolls.
      const container = table.parentElement;
      expect(container).toHaveAttribute('data-slot', 'table-container');
      expect(container).toHaveClass('h-full', 'overflow-auto');

      // And the header is sticky against it.
      expect(screen.getAllByRole('columnheader')[0]).toHaveClass('sticky', 'top-0');
    });
  });

  describe('Dark Mode Compatibility', () => {
    it('should render correctly in dark mode', () => {
      renderWithProviders(
        <div>
          <SelectionToolbar selectedCount={1} onClearSelection={vi.fn()} onExport={vi.fn()} />
          <RunsTable runs={mockRuns.slice(0, 3)} onSelectionChange={vi.fn()} groupBy="none" />
        </div>,
        { initialTheme: 'dark' }
      );

      expect(screen.getByText('1 run selected')).toBeInTheDocument();
      expect(dataRows()).toHaveLength(3);
    });
  });

  describe('Error Handling', () => {
    it('should handle empty data gracefully', () => {
      renderWithProviders(<RunsTable runs={[]} onSelectionChange={vi.fn()} groupBy="none" />);

      expect(dataRows()).toHaveLength(0);
      expect(screen.getByText('No runs found')).toBeInTheDocument();
    });

    it('should handle invalid run data gracefully', () => {
      // Runs with every optional field missing, which is what a CSV-only ingest produces.
      const invalidRuns = [
        { id: 'invalid-1', name: 'Run 1', status: 'pending', createdAt: new Date() },
        { id: 'invalid-2', name: 'Run 2', status: 'running', createdAt: new Date() },
      ] as RunView[];

      renderWithProviders(
        <RunsTable runs={invalidRuns} onSelectionChange={vi.fn()} groupBy="none" />
      );

      expect(dataRows()).toHaveLength(2);
      expect(screen.getByRole('link', { name: 'Run 1' })).toHaveAttribute(
        'href',
        '/runs/invalid-1'
      );
    });
  });

  describe('State Consistency', () => {
    it('keeps a selection made before the page changed', async () => {
      const user = userEvent.setup();

      function StateConsistencyTest() {
        const [runs, setRuns] = React.useState(mockRuns.slice(0, 10));
        const { selectedRunIds, updateSelection, selectionCount } = useRunsSelection(runs);

        return (
          <div>
            <button type="button" onClick={() => setRuns(mockRuns.slice(10, 20))}>
              Next page
            </button>
            <output data-testid="selection-state">{selectionCount}</output>
            <RunsTable
              runs={runs}
              selectedRunIds={selectedRunIds}
              onSelectionChange={updateSelection}
              groupBy="none"
            />
          </div>
        );
      }

      renderWithProviders(<StateConsistencyTest />);

      await user.click(runCheckbox('BPR-2024-001'));
      expect(screen.getByTestId('selection-state')).toHaveTextContent('1');

      await user.click(screen.getByRole('button', { name: 'Next page' }));

      expect(screen.getByRole('link', { name: 'BPR-2024-011' })).toBeInTheDocument();
      expect(screen.getByTestId('selection-state')).toHaveTextContent('1');
    });
  });
});
