import { act, renderHook, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ModuleRegistry, RowApiModule } from 'ag-grid-community';
import { AgGridReact } from 'ag-grid-react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { mergeVisibleSelection, RunsTable } from '../components/runs-table';
import { SelectionToolbar } from '../components/selection-toolbar';
import { useRunsSelection } from '../hooks/use-runs-selection';
import type { RunView } from '../types';
import { generateTestRuns, renderWithProviders } from './test-utils';

describe('Selection Functionality', () => {
  let mockRuns: RunView[];
  let mockOnSelectionChange: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockRuns = generateTestRuns(25); // Generate enough for pagination testing
    mockOnSelectionChange = vi.fn();
  });

  describe('Single Row Selection', () => {
    it('registers the row API used to synchronize selection', () => {
      expect(ModuleRegistry.registerModules).toHaveBeenCalledWith(
        expect.arrayContaining([RowApiModule])
      );
    });

    it('preserves hidden selections while removing deselected visible rows', () => {
      expect(
        mergeVisibleSelection(
          new Set(['visible-selected']),
          new Set(['visible-selected', 'visible-deselected']),
          new Set(['visible-deselected', 'hidden-selected'])
        )
      ).toEqual(new Set(['visible-selected', 'hidden-selected']));
    });

    it('preserves an off-grid selection through component callbacks', async () => {
      const user = userEvent.setup();
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 2)}
          selectedRunIds={new Set(['hidden-run'])}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await user.click(screen.getByTestId('row-checkbox-test-run-1'));
      expect(mockOnSelectionChange).toHaveBeenLastCalledWith(new Set(['test-run-1', 'hidden-run']));

      await user.click(screen.getByTestId('row-checkbox-test-run-1'));
      expect(mockOnSelectionChange).toHaveBeenLastCalledWith(new Set(['hidden-run']));
    });

    it('should render table with selection checkboxes when groupBy is none', async () => {
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 5)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      // Verify the grid is rendered with row data
      expect(screen.getByTestId('ag-grid-mock')).toHaveAttribute('data-row-count', '5');

      // Check that we have checkboxes for selection
      const checkboxes = screen.getAllByRole('checkbox');
      expect(checkboxes.length).toBeGreaterThan(0);
    });

    it('configures AG Grid row selection with the v33 object API', async () => {
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 5)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      const props = vi.mocked(AgGridReact).mock.calls.at(-1)?.[0] as {
        columnDefs: Array<Record<string, unknown>>;
        rowSelection: {
          mode: string;
          headerCheckbox: boolean;
          hideDisabledCheckboxes: boolean;
          enableClickSelection: boolean;
          checkboxes: (params: { data?: { rowType?: string } }) => boolean;
          isRowSelectable: (node: { data?: { rowType?: string } }) => boolean;
        };
        selectionColumnDef: Record<string, unknown>;
        getRowId: (params: {
          data: { rowType: 'data'; data: { id: string } } | { rowType: 'group'; groupKey: string };
        }) => string;
        suppressRowClickSelection?: boolean;
      };

      expect(props.rowSelection).toMatchObject({
        mode: 'multiRow',
        headerCheckbox: true,
        hideDisabledCheckboxes: true,
        enableClickSelection: false,
      });
      expect(props.rowSelection.checkboxes({ data: { rowType: 'data' } })).toBe(true);
      expect(props.rowSelection.checkboxes({ data: { rowType: 'group' } })).toBe(false);
      expect(props.rowSelection.isRowSelectable({ data: { rowType: 'data' } })).toBe(true);
      expect(props.rowSelection.isRowSelectable({ data: { rowType: 'group' } })).toBe(false);
      expect(props.selectionColumnDef).toMatchObject({ pinned: 'left', width: 50 });
      expect(
        props.getRowId({
          data: { rowType: 'group', groupKey: 'status-completed' },
        })
      ).toBe('group-status-completed');
      expect(props.suppressRowClickSelection).toBeUndefined();
      expect(props.columnDefs).not.toEqual(
        expect.arrayContaining([
          expect.objectContaining({
            checkboxSelection: expect.anything(),
          }),
          expect.objectContaining({
            headerCheckboxSelection: expect.anything(),
          }),
        ])
      );
    });

    it('should call selection change callback when row checkbox is clicked', async () => {
      const user = userEvent.setup();

      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 3)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      // Find a row checkbox and click it
      const rowCheckbox = screen.getByTestId('row-checkbox-test-run-1');
      await user.click(rowCheckbox);

      await waitFor(() => {
        expect(mockOnSelectionChange).toHaveBeenCalledWith(new Set(['test-run-1']));
      });
    });
  });

  describe('Select All Functionality', () => {
    it('should have header checkbox when multiple selection is enabled', async () => {
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 5)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      // Find the header checkbox
      const headerCheckbox = screen.getByTestId('header-checkbox');
      expect(headerCheckbox).toBeInTheDocument();
    });

    it('should call selection change when header checkbox is clicked', async () => {
      const user = userEvent.setup();

      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 3)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await waitFor(() => {
        expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      });

      const headerCheckbox = screen.getByTestId('header-checkbox');
      await user.click(headerCheckbox);

      await waitFor(() => {
        expect(mockOnSelectionChange).toHaveBeenCalledWith(
          new Set(['test-run-1', 'test-run-2', 'test-run-3'])
        );
      });
    });
  });

  describe('Selection Toolbar', () => {
    it('should display correct selection count', () => {
      const selectedCount = 3;
      const mockOnClearSelection = vi.fn();
      const mockOnExport = vi.fn();

      renderWithProviders(
        <SelectionToolbar
          selectedCount={selectedCount}
          onClearSelection={mockOnClearSelection}
          onExport={mockOnExport}
        />
      );

      expect(screen.getByText('3 runs selected')).toBeInTheDocument();
    });

    it('should display singular form for single selection', () => {
      renderWithProviders(
        <SelectionToolbar selectedCount={1} onClearSelection={vi.fn()} onExport={vi.fn()} />
      );

      expect(screen.getByText('1 run selected')).toBeInTheDocument();
    });

    it('should not render when no items are selected', () => {
      renderWithProviders(
        <SelectionToolbar selectedCount={0} onClearSelection={vi.fn()} onExport={vi.fn()} />
      );

      // The component returns null when selectedCount is 0, so it won't render any toolbar content
      expect(screen.queryByText(/selected/)).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /clear selection/i })).not.toBeInTheDocument();
    });

    it('should call clear selection when clear button is clicked', async () => {
      const user = userEvent.setup();
      const mockOnClearSelection = vi.fn();

      renderWithProviders(
        <SelectionToolbar
          selectedCount={3}
          onClearSelection={mockOnClearSelection}
          onExport={vi.fn()}
        />
      );

      const clearButton = screen.getByRole('button', { name: /clear selection/i });
      await user.click(clearButton);

      expect(mockOnClearSelection).toHaveBeenCalledOnce();
    });

    it('visibly describes why comparison is disabled', () => {
      const reason = 'Comparisons are limited to 12 runs. Clear selections to continue.';
      renderWithProviders(
        <SelectionToolbar
          selectedCount={13}
          onClearSelection={vi.fn()}
          onExport={vi.fn()}
          onCompare={vi.fn()}
          compareDisabledReason={reason}
        />
      );

      expect(screen.getByText(reason)).toBeVisible();
      expect(screen.getByRole('button', { name: 'Compare' })).toHaveAccessibleDescription(reason);
    });

    it('offers no archive control until a handler is passed', () => {
      renderWithProviders(
        <SelectionToolbar selectedCount={2} onClearSelection={vi.fn()} onExport={vi.fn()} />
      );

      expect(screen.queryByRole('button', { name: 'Archive' })).not.toBeInTheDocument();
    });

    it('calls the archive handler', async () => {
      const user = userEvent.setup();
      const onArchive = vi.fn();
      renderWithProviders(
        <SelectionToolbar
          selectedCount={2}
          onClearSelection={vi.fn()}
          onExport={vi.fn()}
          onArchive={onArchive}
        />
      );

      // "Archive", because DELETE /runs/{id} sets status='archived' and hard-deletes
      // nothing — the label has to describe what the route actually does.
      await user.click(screen.getByRole('button', { name: 'Archive' }));
      expect(onArchive).toHaveBeenCalledOnce();
    });

    it('visibly describes why archiving is disabled', () => {
      const reason = 'Archiving a run needs the admin role in this workspace.';
      renderWithProviders(
        <SelectionToolbar
          selectedCount={2}
          onClearSelection={vi.fn()}
          onExport={vi.fn()}
          onArchive={vi.fn()}
          archiveDisabledReason={reason}
        />
      );

      const button = screen.getByRole('button', { name: 'Archive' });
      expect(button).toBeDisabled();
      expect(screen.getByText(reason)).toBeVisible();
      expect(button).toHaveAccessibleDescription(reason);
    });

    it('should call export with correct format when export buttons are clicked', async () => {
      const user = userEvent.setup();
      const mockOnExport = vi.fn();

      renderWithProviders(
        <SelectionToolbar selectedCount={2} onClearSelection={vi.fn()} onExport={mockOnExport} />
      );

      // Test CSV export
      const csvButton = screen.getByRole('button', { name: /export csv/i });
      await user.click(csvButton);
      expect(mockOnExport).toHaveBeenCalledWith('csv');

      // Test JSON export
      const jsonButton = screen.getByRole('button', { name: /export json/i });
      await user.click(jsonButton);
      expect(mockOnExport).toHaveBeenCalledWith('json');
    });
  });

  describe('useRunsSelection Hook', () => {
    function TestComponent({ runs }: { runs: RunView[] }) {
      const selection = useRunsSelection(runs);

      return (
        <div>
          <div data-testid="selection-count">{selection.selectionCount}</div>
          <div data-testid="selected-ids">{Array.from(selection.selectedRunIds).join(',')}</div>
          <div data-testid="is-all-selected">{selection.isAllSelected.toString()}</div>
          <div data-testid="is-indeterminate">{selection.isIndeterminate.toString()}</div>
          <button
            type="button"
            data-testid="toggle-run-1"
            onClick={() => selection.toggleRunSelection('test-run-1')}
          >
            Toggle Run 1
          </button>
          <button
            type="button"
            data-testid="select-all"
            onClick={() => selection.selectAll(runs.map((r) => r.id))}
          >
            Select All
          </button>
          <button type="button" data-testid="clear-selection" onClick={selection.clearSelection}>
            Clear
          </button>
        </div>
      );
    }

    it('should initialize with no selections', () => {
      renderWithProviders(<TestComponent runs={mockRuns.slice(0, 3)} />);

      expect(screen.getByTestId('selection-count')).toHaveTextContent('0');
      expect(screen.getByTestId('selected-ids')).toHaveTextContent('');
      expect(screen.getByTestId('is-all-selected')).toHaveTextContent('false');
      expect(screen.getByTestId('is-indeterminate')).toHaveTextContent('false');
    });

    it('should toggle single run selection', async () => {
      const user = userEvent.setup();
      renderWithProviders(<TestComponent runs={mockRuns.slice(0, 3)} />);

      const toggleButton = screen.getByTestId('toggle-run-1');
      await user.click(toggleButton);

      expect(screen.getByTestId('selection-count')).toHaveTextContent('1');
      expect(screen.getByTestId('selected-ids')).toHaveTextContent('test-run-1');
      expect(screen.getByTestId('is-indeterminate')).toHaveTextContent('true');

      // Toggle again to unselect
      await user.click(toggleButton);

      expect(screen.getByTestId('selection-count')).toHaveTextContent('0');
      expect(screen.getByTestId('selected-ids')).toHaveTextContent('');
    });

    it('should select all runs', async () => {
      const user = userEvent.setup();
      const testRuns = mockRuns.slice(0, 3);
      renderWithProviders(<TestComponent runs={testRuns} />);

      const selectAllButton = screen.getByTestId('select-all');
      await user.click(selectAllButton);

      expect(screen.getByTestId('selection-count')).toHaveTextContent('3');
      expect(screen.getByTestId('is-all-selected')).toHaveTextContent('true');
      expect(screen.getByTestId('is-indeterminate')).toHaveTextContent('false');
    });

    it('retains only the named runs, wherever they were selected', async () => {
      // Page-independent on purpose: `updateSelection` is told the selection for the
      // current page, so narrowing a cross-page selection through it would keep off-page
      // rows that should have gone and drop named ones that are off-page.
      const runs = generateTestRuns(3);
      const { result } = renderHook(() => useRunsSelection(runs));

      act(() => result.current.selectAll(runs.map((run) => run.id)));
      act(() => result.current.retainSelection(new Set([runs[1].id])));

      expect(result.current.selectedRunIds).toEqual(new Set([runs[1].id]));
      expect(result.current.selectedRuns.map((run) => run.id)).toEqual([runs[1].id]);
      expect(result.current.selectionCount).toBe(1);
    });

    it('keeps an off-page run it was told to retain', async () => {
      const pageOne = generateTestRuns(2);
      const { result, rerender } = renderHook(({ runs }) => useRunsSelection(runs), {
        initialProps: { runs: pageOne },
      });

      act(() => result.current.selectAll(pageOne.map((run) => run.id)));
      // Paginate: the previously selected rows are no longer on screen.
      const pageTwo = generateTestRuns(2);
      rerender({ runs: pageTwo });
      act(() => result.current.retainSelection(new Set([pageOne[0].id])));

      expect(result.current.selectedRunIds).toEqual(new Set([pageOne[0].id]));
      // The row survives too, rebuilt from the existing lookup rather than from `runs`.
      expect(result.current.selectedRuns.map((run) => run.id)).toEqual([pageOne[0].id]);
    });

    it('should clear all selections', async () => {
      const user = userEvent.setup();
      renderWithProviders(<TestComponent runs={mockRuns.slice(0, 3)} />);

      // First select all
      await user.click(screen.getByTestId('select-all'));
      expect(screen.getByTestId('selection-count')).toHaveTextContent('3');

      // Then clear
      await user.click(screen.getByTestId('clear-selection'));
      expect(screen.getByTestId('selection-count')).toHaveTextContent('0');
      expect(screen.getByTestId('is-all-selected')).toHaveTextContent('false');
    });

    it('should show indeterminate state when some items are selected', async () => {
      const user = userEvent.setup();
      renderWithProviders(<TestComponent runs={mockRuns.slice(0, 3)} />);

      // Select only one run
      await user.click(screen.getByTestId('toggle-run-1'));

      expect(screen.getByTestId('is-all-selected')).toHaveTextContent('false');
      expect(screen.getByTestId('is-indeterminate')).toHaveTextContent('true');
    });
  });

  describe('Selection Persistence', () => {
    it('should re-render table when data changes (simulating pagination)', () => {
      // Initial render with first set of runs
      const { rerender } = renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 5)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      // Simulate selection by checking if grid renders
      expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      expect(screen.getByTestId('ag-grid-mock')).toHaveAttribute('data-row-count', '5');

      // Re-render with different set of runs (simulating page change)
      rerender(
        <RunsTable
          runs={mockRuns.slice(5, 10)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      // Grid should still be present and functional with new data
      expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();
      expect(screen.getByTestId('ag-grid-mock')).toHaveAttribute('data-row-count', '5');
    });
  });

  describe('Selection with Grouping', () => {
    it('should render table with grouping enabled', async () => {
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

      // When grouping is enabled, the table should still render
      expect(screen.getByTestId('ag-grid-mock')).toBeInTheDocument();

      // Should have both group rows and data rows
      const gridContent = screen.getByTestId('grid-content');
      expect(gridContent).toBeInTheDocument();
    });
  });

  describe('Export with Selection', () => {
    it('should call export function when export buttons are clicked', async () => {
      const user = userEvent.setup();
      const mockExport = vi.fn();

      renderWithProviders(
        <SelectionToolbar selectedCount={2} onClearSelection={vi.fn()} onExport={mockExport} />
      );

      // Test CSV export
      const csvButton = screen.getByRole('button', { name: /export csv/i });
      await user.click(csvButton);
      expect(mockExport).toHaveBeenCalledWith('csv');

      // Test JSON export
      const jsonButton = screen.getByRole('button', { name: /export json/i });
      await user.click(jsonButton);
      expect(mockExport).toHaveBeenCalledWith('json');
    });
  });
});
