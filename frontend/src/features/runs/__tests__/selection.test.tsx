import { act, renderHook, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, type Mock, vi } from 'vitest';
import { generateTestRuns, renderWithProviders, runCheckbox } from '@/__tests__/test-utils';
import type { RunView } from '@/lib/run-types';
import { RunsTable } from '../components/runs-table';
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
  });

  describe('Select All Functionality', () => {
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

    it('disables Compare past the cohort cap and says by how much', async () => {
      await renderToolbar({ selectedCount: 13 });

      const compare = screen.getByTestId('compare-runs-button');
      expect(compare).toBeDisabled();
      expect(
        screen.getByText('Compare takes at most 12 runs. 13 are selected.')
      ).toBeInTheDocument();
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
  });
});
