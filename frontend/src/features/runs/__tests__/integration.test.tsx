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
  status: [],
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
            if (filters.status.length > 0 && !filters.status.includes(run.status)) return false;
            if (filters.searchQuery && !run.name.includes(filters.searchQuery)) return false;
            return true;
          });
        }, [filters]);

        const updateFilters = (newFilters: Partial<RunsFilterState>) => {
          setFilters((prev) => ({ ...prev, ...newFilters }));
        };

        const { selectedRunIds, updateSelection, clearSelection, selectionCount, selectedRuns } =
          useRunsSelection(filteredRuns);

        const [groupBy, setGroupBy] = React.useState<'none' | 'experiment' | 'program'>('none');
        const [exported, setExported] = React.useState<string[]>([]);

        const handleExport = () => setExported(selectedRuns.map((run) => run.name));

        return (
          <div>
            <button type="button" onClick={() => updateFilters({ status: [RunStatus.COMPLETED] })}>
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
              onCompare={() => {}}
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

      // 3. Group them: the same rows, now under headers that can be folded away.
      await user.click(screen.getByRole('button', { name: 'Group by Experiment' }));
      expect(dataRows()).toHaveLength(25);
      expect(screen.getAllByRole('button', { expanded: true })).toHaveLength(3);

      // 4. Back to a flat list, and select two runs.
      await user.click(screen.getByRole('button', { name: 'No Grouping' }));
      await user.click(runCheckbox('BPR-2024-001'));
      await user.click(runCheckbox('BPR-2024-005'));
      expect(screen.getByTestId('runs-selection-toolbar')).toHaveTextContent('2 of 12 selected');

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

    // The default is Started descending and the header says so: "sort state is visible,
    // never inferred". Clicking back onto it drops `?sort=` rather than writing the
    // default out, so a shared link still says only what was chosen.
    it('cycles a column ascending, descending, then back to the default order', async () => {
      const user = userEvent.setup();
      renderWithProviders(<SortableTable />);

      const started = () => screen.getByRole('columnheader', { name: /Started/ });
      const duration = () => screen.getByRole('columnheader', { name: /Duration/ });
      expect(started()).toHaveAttribute('aria-sort', 'descending');

      await user.click(screen.getByRole('button', { name: 'Duration' }));
      expect(screen.getByTestId('sort')).toHaveTextContent('duration_hours:asc');
      expect(duration()).toHaveAttribute('aria-sort', 'ascending');
      expect(started()).toHaveAttribute('aria-sort', 'none');

      await user.click(screen.getByRole('button', { name: 'Duration' }));
      expect(screen.getByTestId('sort')).toHaveTextContent('duration_hours:desc');
      expect(duration()).toHaveAttribute('aria-sort', 'descending');

      // No third "unsorted" step: the list always has an order, so the cycle is asc/desc.
      // Returning to the default is asking Started for descending again.
      await user.click(screen.getByRole('button', { name: 'Duration' }));
      expect(screen.getByTestId('sort')).toHaveTextContent('duration_hours:asc');

      await user.click(screen.getByRole('button', { name: 'Started' }));
      await user.click(screen.getByRole('button', { name: 'Started' }));
      expect(screen.getByTestId('sort')).toHaveTextContent('default');
      expect(started()).toHaveAttribute('aria-sort', 'descending');
    });

    it('drops the sort param when the reader asks for the default order by hand', async () => {
      const user = userEvent.setup();
      renderWithProviders(<SortableTable />);

      // Started is already descending, so the first click is ascending and the second
      // lands back on the default — which is "no order named" as far as the URL goes.
      await user.click(screen.getByRole('button', { name: 'Started' }));
      expect(screen.getByTestId('sort')).toHaveTextContent('start_time:asc');

      await user.click(screen.getByRole('button', { name: 'Started' }));
      expect(screen.getByTestId('sort')).toHaveTextContent('default');
      expect(screen.getByRole('columnheader', { name: /Started/ })).toHaveAttribute(
        'aria-sort',
        'descending'
      );
    });

    it('sorts by one column at a time', async () => {
      const user = userEvent.setup();
      renderWithProviders(<SortableTable />);

      await user.click(screen.getByRole('button', { name: 'Run' }));
      await user.click(screen.getByRole('button', { name: 'Duration' }));

      expect(screen.getByTestId('sort')).toHaveTextContent('duration_hours:asc');
      expect(screen.getByRole('columnheader', { name: /Run/ })).toHaveAttribute(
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

      expect(screen.queryByRole('button', { name: 'Started' })).toBeNull();
      expect(screen.getByRole('columnheader', { name: /Started/ })).not.toHaveAttribute(
        'aria-sort'
      );
    });

    // Server-side sorting is the point (#560): the table holds one page, so reordering
    // the rows it already has could never surface the oldest run in the workspace.
    it('never reorders the rows it was given', async () => {
      const user = userEvent.setup();
      renderWithProviders(<SortableTable />);

      await user.click(screen.getByRole('button', { name: 'Run' }));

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
      // The run's name is a link, never a button: it navigates. The row's own actions are
      // buttons only where they act rather than navigate — Compare routes, so it is a
      // link too, and the only button left in a row is its checkbox.
      const links = within(row).getAllByRole('link');
      expect(links.map((link) => link.getAttribute('href'))).toEqual([
        '/runs/test-run-1',
        '/runs/test-run-1',
      ]);
      // Compare acts on the caller's behalf rather than navigating to a fixed href, so it
      // is the one button in the row — and it is inside the row, not a menu beside it.
      expect(within(row).getAllByRole('button').map((button) => button.textContent)).toEqual([
        'Compare',
      ]);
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
          <SelectionToolbar
            selectedCount={1}
            onClearSelection={vi.fn()}
            onExport={vi.fn()}
            onCompare={vi.fn()}
          />
          <RunsTable runs={mockRuns.slice(0, 3)} onSelectionChange={vi.fn()} groupBy="none" />
        </div>,
        { initialTheme: 'dark' }
      );

      expect(screen.getByTestId('runs-selection-toolbar')).toHaveTextContent('1 of 12 selected');
      expect(dataRows()).toHaveLength(3);
    });
  });

  describe('Error Handling', () => {
    it('should handle empty data gracefully', () => {
      renderWithProviders(<RunsTable runs={[]} onSelectionChange={vi.fn()} groupBy="none" />);

      // The table keeps its header and its geometry; what the empty body says is the
      // caller's, because "no matches" and "no runs at all" are different questions.
      expect(dataRows()).toHaveLength(0);
      expect(screen.getAllByRole('columnheader').length).toBeGreaterThan(0);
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
