import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { RunsTable } from '../components/runs-table';
import { formatDuration, formatRunDate } from '../lib/run-utils';
import { RunStatus, type RunView } from '../types';
import { dataRows, generateTestRuns, renderWithProviders, runCheckbox } from './test-utils';

/** What the runs view asks the list endpoint for, and therefore what one page holds. */
const RUNS_PAGE_SIZE = 50;

describe('Paging the runs table', () => {
  let mockRuns: RunView[];
  let mockOnSelectionChange: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockRuns = generateTestRuns(150);
    mockOnSelectionChange = vi.fn();
  });

  describe('A page of rows', () => {
    it('renders exactly the rows it was handed, one row each', () => {
      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, RUNS_PAGE_SIZE)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      expect(dataRows()).toHaveLength(RUNS_PAGE_SIZE);
      expect(screen.getByRole('link', { name: 'BPR-2024-001' })).toBeInTheDocument();
      expect(screen.getByRole('link', { name: 'BPR-2024-050' })).toBeInTheDocument();
      // The table never pages by itself: run 51 is on the server's next page, not hidden
      // behind a client-side page control.
      expect(screen.queryByRole('link', { name: 'BPR-2024-051' })).toBeNull();
    });

    it('shows a short page whole', () => {
      renderWithProviders(
        <RunsTable
          runs={generateTestRuns(10)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      expect(dataRows()).toHaveLength(10);
    });

    it('keeps its header and says so when there is nothing to list', () => {
      renderWithProviders(
        <RunsTable
          runs={[]}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
          emptyBody={<p>Nothing here</p>}
        />
      );

      expect(dataRows()).toHaveLength(0);
      expect(screen.getAllByRole('columnheader')).toHaveLength(6);
      expect(screen.getByText('Nothing here')).toBeInTheDocument();
      expect(
        screen.getByRole('checkbox', { name: 'Select all runs on this page' })
      ).toBeDisabled();
    });
  });

  describe('Moving between pages', () => {
    it('swaps one page of rows for the next', () => {
      const { rerender } = renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 25)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      expect(screen.getByRole('link', { name: 'BPR-2024-001' })).toBeInTheDocument();

      rerender(
        <RunsTable
          runs={mockRuns.slice(25, 50)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      expect(dataRows()).toHaveLength(25);
      expect(screen.getByRole('link', { name: 'BPR-2024-026' })).toBeInTheDocument();
      expect(screen.queryByRole('link', { name: 'BPR-2024-001' })).toBeNull();
    });

    it('carries a selection made on one page across to the next', async () => {
      const user = userEvent.setup();
      const { rerender } = renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, 20)}
          selectedRunIds={new Set()}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await user.click(runCheckbox('BPR-2024-001'));
      expect(mockOnSelectionChange).toHaveBeenCalledWith(new Set(['test-run-1']));

      // Page two: the selected run is off-screen, and selecting a row here must not
      // discard it — that merge is the whole reason `mergeVisibleSelection` exists.
      rerender(
        <RunsTable
          runs={mockRuns.slice(20, 40)}
          selectedRunIds={new Set(['test-run-1'])}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      await user.click(runCheckbox('BPR-2024-021'));
      expect(mockOnSelectionChange).toHaveBeenLastCalledWith(
        new Set(['test-run-21', 'test-run-1'])
      );
    });

    it('shows a filtered result set as its own page', () => {
      const completed = mockRuns.filter((run) => run.status === RunStatus.COMPLETED);

      renderWithProviders(
        <RunsTable runs={completed} onSelectionChange={mockOnSelectionChange} groupBy="none" />
      );

      expect(dataRows()).toHaveLength(completed.length);
    });
  });

  describe('Cells', () => {
    // Six columns, in the spec's order: select, Run, Status, Started, Duration, actions.
    // Program and site are the Run cell's second line rather than columns of their own,
    // which is what buys the width the quality and metric columns need.
    it('prints the columns the reader came for', () => {
      const run = generateTestRuns(1)[0];
      run.program = 'mAb-1';
      run.site = 'Basel';
      run.durationHours = 36;

      renderWithProviders(
        <RunsTable runs={[run]} onSelectionChange={mockOnSelectionChange} groupBy="none" />
      );

      const [row] = dataRows();
      const cells = within(row).getAllByRole('cell');
      expect(cells[1]).toHaveTextContent(run.name);
      expect(cells[1]).toHaveTextContent('mAb-1 · Basel');
      expect(cells[3]).toHaveTextContent(formatRunDate(run.startTime));
      expect(cells[4]).toHaveTextContent(formatDuration(36));
    });

    it('drops the second line in compact density', () => {
      const run = generateTestRuns(1)[0];
      run.program = 'mAb-1';
      run.site = 'Basel';

      renderWithProviders(
        <RunsTable
          runs={[run]}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
          density="compact"
        />
      );

      const [row] = dataRows();
      const cells = within(row).getAllByRole('cell');
      expect(cells[1]).toHaveTextContent(run.name);
      expect(cells[1]).not.toHaveTextContent('mAb-1 · Basel');
    });

    it('leaves a dash where a run has nothing to report', () => {
      const run = generateTestRuns(1)[0];
      run.startTime = undefined;
      run.endTime = undefined;
      run.durationHours = undefined;

      renderWithProviders(
        <RunsTable runs={[run]} onSelectionChange={mockOnSelectionChange} groupBy="none" />
      );

      const [row] = dataRows();
      const cells = within(row).getAllByRole('cell');
      expect(cells[3]).toHaveTextContent('--');
      expect(cells[4]).toHaveTextContent('--');
    });

    it('badges the status as a word, not a raw enum', () => {
      const run = generateTestRuns(1)[0];
      run.status = RunStatus.ABORTED;

      renderWithProviders(
        <RunsTable runs={[run]} onSelectionChange={mockOnSelectionChange} groupBy="none" />
      );

      expect(screen.getByText('Aborted')).toBeInTheDocument();
    });
  });

  describe('Density', () => {
    it('gives a compact row less height than a comfortable one', () => {
      const runs = generateTestRuns(1);
      const { rerender } = renderWithProviders(
        <RunsTable
          runs={runs}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
          density="comfortable"
        />
      );

      expect(dataRows()[0].className).toContain('h-[38px]');

      rerender(
        <RunsTable
          runs={runs}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
          density="compact"
        />
      );

      expect(dataRows()[0].className).toContain('h-7');
    });
  });

  describe('Rendering cost', () => {
    it('renders a full page without a virtualizer', () => {
      const start = performance.now();

      renderWithProviders(
        <RunsTable
          runs={mockRuns.slice(0, RUNS_PAGE_SIZE)}
          onSelectionChange={mockOnSelectionChange}
          groupBy="none"
        />
      );

      // A smoke signal, not a benchmark: shared CI runners are noisy. The point is that
      // 50 rows of plain DOM is cheap enough that no virtualization is warranted (#567).
      expect(performance.now() - start).toBeLessThan(2000);
      expect(dataRows()).toHaveLength(RUNS_PAGE_SIZE);
    });
  });
});
