import { act, renderHook, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, type Mock, vi } from 'vitest';
import {
  dataRows,
  generateTestRuns,
  renderWithProviders,
  runCheckbox,
} from '@/__tests__/test-utils';
import type { RunView } from '@/lib/run-types';
import { mergeVisibleSelection, RunsTable } from '../components/runs-table';
import { SelectionToolbar } from '../components/selection-toolbar';
import { useRunsSelection } from '../hooks/use-runs-selection';

describe('Selection Functionality', () => {
  let mockRuns: RunView[];
  let mockOnSelectionChange: Mock<(selectedIds: Set<string>) => void>;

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
      const { rerender } = await renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 2)}
          selectedRunIds={new Set(['hidden-run'])}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await user.click(runCheckbox('BPR-2024-001'));
      expect(mockOnSelectionChange).toHaveBeenLastCalledWith(new Set(['test-run-1', 'hidden-run']));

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

    it('gives every run row a checkbox labelled with the run name', async () => {
      await renderWithProviders(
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

    it('links each name to the run', async () => {
      await renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 3)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      const link = screen.getByRole('link', { name: 'BPR-2024-002' });
      expect(link).toHaveAttribute('href', '/runs/test-run-2');
      expect(link.closest('button')).toBeNull();
      expect(
        within(link.closest('tr')!)
          .getAllByRole('button')
          .map((button) => button.textContent)
      ).toEqual(['Compare']);
    });

    it('is a data table, not a grid', async () => {
      await renderWithProviders(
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
      expect(screen.getAllByRole('columnheader')).toHaveLength(6);
      for (const header of screen.getAllByRole('columnheader')) {
        expect(header).toHaveAttribute('scope', 'col');
      }
    });
  });

  describe('Select All Functionality', () => {
    it('offers a header checkbox that reports the page as partly selected', async () => {
      await renderWithProviders(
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

    it('reads as checked once every row on the page is selected', async () => {
      await renderWithProviders(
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

    it('selects nothing but the page it can see', async () => {
      const user = userEvent.setup();

      await renderWithProviders(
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

      await renderWithProviders(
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

      await user.tab();
      expect(screen.getByRole('link', { name: 'BPR-2024-001' })).toHaveFocus();
      await user.tab();
      await user.tab();
      await user.tab();
      expect(runCheckbox('BPR-2024-002')).toHaveFocus();

      await user.keyboard(' ');
      expect(mockOnSelectionChange).toHaveBeenLastCalledWith(new Set(['test-run-2']));
    });

    it('puts every sortable header on the tab ring', async () => {
      const user = userEvent.setup();

      await renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 1)}
          onSelectionChange={mockOnSelectionChange}
          onSortChange={vi.fn()}
          groupBy="none"
        />
      );

      const headerCheckbox = screen.getByRole('checkbox', { name: 'Select all runs on this page' });
      headerCheckbox.focus();

      for (const label of ['Run', 'Status', 'Started', 'Duration']) {
        await user.tab();
        expect(screen.getByRole('button', { name: label })).toHaveFocus();
      }
    });
  });

  describe('Selection Toolbar', () => {
    function renderToolbar(props: Partial<Parameters<typeof SelectionToolbar>[0]> = {}) {
      return renderWithProviders(
        <SelectionToolbar
          selectedCount={3}
          compareLimit={12}
          onClearSelection={vi.fn()}
          onExport={vi.fn()}
          onCompare={vi.fn()}
          {...props}
        />
      );
    }

    it.each([1, 3, 4])(
      'says how much of the compare cohort %i selected runs spend',
      async (count) => {
        await renderToolbar({ selectedCount: count });

        expect(screen.getByTestId('runs-selection-toolbar')).toHaveTextContent(
          `${count} of 12 selected`
        );
        expect(screen.getByTitle('Compare takes at most 12 runs.')).toBeInTheDocument();
      }
    );

    it('should not render when no items are selected', async () => {
      await renderToolbar({ selectedCount: 0 });

      expect(screen.queryByTestId('runs-selection-toolbar')).not.toBeInTheDocument();
    });

    it('should call clear selection when clear button is clicked', async () => {
      const user = userEvent.setup();
      const mockOnClearSelection = vi.fn();

      await renderToolbar({ onClearSelection: mockOnClearSelection });

      await user.click(screen.getByRole('button', { name: 'Clear' }));

      expect(mockOnClearSelection).toHaveBeenCalledOnce();
    });

    it('names the one run in the singular, and more in the plural', async () => {
      const { unmount } = await renderToolbar({ selectedCount: 1 });
      expect(screen.getByTestId('compare-runs-button')).toHaveAccessibleName('Compare 1 run');
      unmount();

      await renderToolbar({ selectedCount: 3 });
      expect(screen.getByTestId('compare-runs-button')).toHaveAccessibleName('Compare 3 runs');
    });

    it('floats over the content unless docked under it', async () => {
      const { unmount } = await renderToolbar();
      const floating = screen.getByTestId('runs-selection-toolbar');
      expect(floating).toHaveAttribute('data-placement', 'floating');
      expect(floating).toHaveClass('absolute');
      unmount();

      await renderToolbar({ docked: true });
      const docked = screen.getByTestId('runs-selection-toolbar');
      expect(docked).toHaveAttribute('data-placement', 'docked');
      expect(docked).toHaveClass('relative');
      expect(docked).not.toHaveClass('absolute');
    });

    it('disables Compare past the cohort cap and says by how much', async () => {
      await renderToolbar({ selectedCount: 13 });

      const compare = screen.getByTestId('compare-runs-button');
      expect(compare).toBeDisabled();
      expect(
        screen.getByText('Compare takes at most 12 runs. 13 are selected.')
      ).toBeInTheDocument();
    });

    it('offers no archive control at all without a handler', async () => {
      await renderToolbar();

      expect(screen.queryByRole('button', { name: 'Archive' })).not.toBeInTheDocument();
    });

    it('calls the archive handler', async () => {
      const user = userEvent.setup();
      const onArchive = vi.fn();
      await renderToolbar({ selectedCount: 2, onArchive });

      await user.click(screen.getByRole('button', { name: 'Archive' }));
      expect(onArchive).toHaveBeenCalledOnce();
    });

    it('exports the selection as CSV', async () => {
      const user = userEvent.setup();
      const mockOnExport = vi.fn();

      await renderToolbar({ selectedCount: 2, onExport: mockOnExport });

      await user.click(screen.getByRole('button', { name: 'Export CSV' }));
      expect(mockOnExport).toHaveBeenCalledOnce();
    });
  });

  describe('useRunsSelection Hook', () => {
    it('retains only the named runs, wherever they were selected', async () => {
      const runs = generateTestRuns(3);
      const { result } = renderHook(() => useRunsSelection(runs));

      act(() => result.current.updateSelection(new Set(runs.map((run) => run.id))));
      act(() => result.current.retainSelection(new Set([runs[1].id])));

      expect(result.current.selectedRunIds).toEqual(new Set([runs[1].id]));
      expect(result.current.selectedRuns.map((run) => run.id)).toEqual([runs[1].id]);
      expect(result.current.selectionCount).toBe(1);
    });

    it('lists the runs in the order they were picked, not the order of the rows', () => {
      const runs = generateTestRuns(3);
      const { result } = renderHook(() => useRunsSelection(runs));

      act(() => result.current.updateSelection(new Set([runs[2].id])));
      act(() => result.current.updateSelection(new Set([runs[0].id, runs[2].id])));
      act(() => result.current.updateSelection(new Set([runs[0].id, runs[1].id, runs[2].id])));

      expect([...result.current.selectedRunIds]).toEqual([
        'test-run-3',
        'test-run-1',
        'test-run-2',
      ]);
    });

    it('keeps an off-page run it was told to retain', async () => {
      const pageOne = generateTestRuns(2);
      const { result, rerender } = renderHook(({ runs }) => useRunsSelection(runs), {
        initialProps: { runs: pageOne },
      });

      act(() => result.current.updateSelection(new Set(pageOne.map((run) => run.id))));
      const pageTwo = generateTestRuns(4).slice(2);
      rerender({ runs: pageTwo });
      act(() => result.current.retainSelection(new Set([pageOne[0].id])));

      expect(result.current.selectedRunIds).toEqual(new Set([pageOne[0].id]));
      expect(result.current.selectedRuns).toEqual([pageOne[0]]);
      act(() => result.current.updateSelection(new Set([pageOne[1].id, pageTwo[0].id])));
      expect(result.current.selectedRunIds).toEqual(new Set([pageOne[0].id, pageTwo[0].id]));
      expect(result.current.selectedRuns).toEqual([pageOne[0], pageTwo[0]]);
      act(() => result.current.clearSelection());
      expect(result.current.selectedRuns).toEqual([]);
    });
  });
});
