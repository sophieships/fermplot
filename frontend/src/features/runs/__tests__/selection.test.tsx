import { act, renderHook, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { mergeVisibleSelection, RunsTable } from '../components/runs-table';
import { SelectionToolbar } from '../components/selection-toolbar';
import { useRunsSelection } from '../hooks/use-runs-selection';
import type { RunView } from '../types';
import { dataRows, generateTestRuns, renderWithProviders, runCheckbox } from './test-utils';

describe('Selection Functionality', () => {
  let mockRuns: RunView[];
  let mockOnSelectionChange: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockRuns = generateTestRuns(25); // Generate enough for pagination testing
    mockOnSelectionChange = vi.fn();
  });

  describe('Single Row Selection', () => {
    it('preserves hidden selections while removing deselected visible rows', () => {
      expect(
        mergeVisibleSelection(
          new Set(['visible-selected']),
          new Set(['visible-selected', 'visible-deselected']),
          new Set(['visible-deselected', 'hidden-selected'])
        )
      ).toEqual(new Set(['visible-selected', 'hidden-selected']));
    });

    it('preserves an off-page selection through component callbacks', async () => {
      const user = userEvent.setup();
      const { rerender } = renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 2)}
          selectedRunIds={new Set(['hidden-run'])}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await user.click(runCheckbox('BPR-2024-001'));
      expect(mockOnSelectionChange).toHaveBeenLastCalledWith(new Set(['test-run-1', 'hidden-run']));

      // The parent owns the selection, so the row only shows as checked once it comes back.
      rerender(
        <RunsTable
          runs={mockRuns.slice(0, 2)}
          selectedRunIds={new Set(['hidden-run', 'test-run-1'])}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );
      expect(runCheckbox('BPR-2024-001')).toBeChecked();

      await user.click(runCheckbox('BPR-2024-001'));
      expect(mockOnSelectionChange).toHaveBeenLastCalledWith(new Set(['hidden-run']));
    });

    it('gives every run row a checkbox labelled with the run name', () => {
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 5)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      expect(dataRows()).toHaveLength(5);
      for (const run of mockRuns.slice(0, 5)) {
        expect(runCheckbox(run.name)).toBeInTheDocument();
      }
    });

    it('links each name to the run, without prefetching it', () => {
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 3)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      const link = screen.getByRole('link', { name: 'BPR-2024-002' });
      expect(link).toHaveAttribute('href', '/runs/test-run-2');
      // next/link renders no `prefetch` attribute; what it does render is a plain anchor
      // with no speculative fetch attached. The regression this guards is a link that
      // starts prefetching a whole RSC payload per visible row (#546).
      expect(link).not.toHaveAttribute('data-prefetch');
    });

    it('is a data table, not a grid', () => {
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 3)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      const table = screen.getByRole('table', { name: 'Run library' });
      expect(table).toBeInTheDocument();
      expect(screen.queryByRole('grid')).toBeNull();
      expect(screen.queryByRole('gridcell')).toBeNull();
      expect(screen.getAllByRole('columnheader')).toHaveLength(10);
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

      await user.click(runCheckbox('BPR-2024-001'));

      expect(mockOnSelectionChange).toHaveBeenCalledWith(new Set(['test-run-1']));
    });
  });

  describe('Select All Functionality', () => {
    it('offers a header checkbox that reports the page as partly selected', () => {
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 3)}
          selectedRunIds={new Set(['test-run-1'])}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      const header = screen.getByRole('checkbox', { name: 'Select all runs on this page' });
      expect(header).toHaveAttribute('aria-checked', 'mixed');
    });

    it('reads as checked once every row on the page is selected', () => {
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 3)}
          selectedRunIds={new Set(['test-run-1', 'test-run-2', 'test-run-3'])}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      expect(
        screen.getByRole('checkbox', { name: 'Deselect all runs on this page' })
      ).toBeChecked();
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

      await user.click(screen.getByRole('checkbox', { name: 'Select all runs on this page' }));

      expect(mockOnSelectionChange).toHaveBeenCalledWith(
        new Set(['test-run-1', 'test-run-2', 'test-run-3'])
      );
    });

    it('selects nothing but the page it can see', async () => {
      const user = userEvent.setup();

      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 2)}
          selectedRunIds={new Set(['off-page-run'])}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await user.click(screen.getByRole('checkbox', { name: 'Select all runs on this page' }));

      expect(mockOnSelectionChange).toHaveBeenCalledWith(
        new Set(['test-run-1', 'test-run-2', 'off-page-run'])
      );
    });
  });

  describe('Keyboard selection', () => {
    it('reaches every checkbox with Tab and toggles it with Space', async () => {
      const user = userEvent.setup();

      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 2)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      const first = runCheckbox('BPR-2024-001');
      first.focus();
      expect(first).toHaveFocus();

      await user.keyboard(' ');
      expect(mockOnSelectionChange).toHaveBeenLastCalledWith(new Set(['test-run-1']));

      // Tab leaves the checkbox for the row's own link, then the next row's checkbox --
      // ordinary document order, because there is no roving focus to escape from.
      await user.tab();
      expect(screen.getByRole('link', { name: 'BPR-2024-001' })).toHaveFocus();
      await user.tab();
      expect(runCheckbox('BPR-2024-002')).toHaveFocus();

      await user.keyboard(' ');
      expect(mockOnSelectionChange).toHaveBeenLastCalledWith(new Set(['test-run-2']));
    });

    it('puts every sortable header on the tab ring', async () => {
      const user = userEvent.setup();

      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 1)}
          onSelectionChange={mockOnSelectionChange}
          onSortChange={vi.fn()}
          groupBy="none"
        />
      );

      const headerCheckbox = screen.getByRole('checkbox', { name: 'Select all runs on this page' });
      headerCheckbox.focus();

      for (const label of [
        'Name',
        'Status',
        'Start Time',
        'End Time',
        'Duration',
        'Created At',
        'Program',
        'Site',
        'Scale (L)',
      ]) {
        await user.tab();
        expect(screen.getByRole('button', { name: label })).toHaveFocus();
      }
    });
  });

  describe('Group rows', () => {
    it('gives a group row no checkbox of its own', () => {
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 6)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="program"
        />
      );

      const groupRows = screen
        .getAllByRole('row')
        .filter((row) => within(row).queryByRole('button', { expanded: false }) !== null);

      expect(groupRows.length).toBeGreaterThan(0);
      for (const row of groupRows) {
        expect(within(row).queryByRole('checkbox')).toBeNull();
      }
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
    it('shows the next page of runs when the data changes', () => {
      const { rerender } = renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 5)}
          selectedRunIds={new Set(['test-run-1'])}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      expect(dataRows()).toHaveLength(5);
      expect(runCheckbox('BPR-2024-001')).toBeChecked();

      rerender(
        <RunsTable
          runs={mockRuns.slice(5, 10)}
          selectedRunIds={new Set(['test-run-1'])}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      expect(dataRows()).toHaveLength(5);
      expect(screen.getByRole('link', { name: 'BPR-2024-006' })).toBeInTheDocument();
      // The off-page run stays selected: the table never rewrites the set it was handed.
      expect(mockOnSelectionChange).not.toHaveBeenCalled();
    });
  });

  describe('Selection with Grouping', () => {
    it("hides a group's rows until the group is expanded", async () => {
      const user = userEvent.setup();
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 6)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="experiment"
        />
      );

      expect(screen.queryAllByRole('checkbox', { name: /^Select BPR/ })).toHaveLength(0);

      const [firstGroup] = screen.getAllByRole('button', { expanded: false });
      await user.click(firstGroup);

      expect(firstGroup).toHaveAttribute('aria-expanded', 'true');
      // test-exp-1 holds runs 1 and 4; both arrive with the group, both selectable.
      expect(dataRows()).toHaveLength(2);
      expect(runCheckbox('BPR-2024-001')).toBeInTheDocument();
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
