import { screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import {
  dataRows,
  generateTestRun,
  generateTestRuns,
  renderWithProviders,
} from '@/__tests__/test-utils';
import { RunStatus } from '@/lib/run-status';
import { RunsTable } from '../components/runs-table';

describe('RunsTable pages', () => {
  it('renders the supplied page with plain headers when sorting is unavailable', async () => {
    const runs = generateTestRuns(51).slice(0, 50);
    await renderWithProviders(<RunsTable runs={runs} onSelectionChange={vi.fn()} groupBy="none" />);

    expect(dataRows()).toHaveLength(50);
    expect(screen.getByRole('link', { name: 'BPR-2024-001' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'BPR-2024-050' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'BPR-2024-051' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Started' })).toBeNull();
    expect(screen.getByRole('columnheader', { name: 'Started' })).not.toHaveAttribute('aria-sort');
  });

  it('retains its headers and disables selection when the page is empty', async () => {
    await renderWithProviders(
      <RunsTable
        runs={[]}
        onSelectionChange={vi.fn()}
        groupBy="none"
        emptyBody={<p>Nothing here</p>}
      />
    );
    expect(dataRows()).toHaveLength(0);
    expect(screen.getAllByRole('columnheader')).toHaveLength(6);
    expect(screen.getByText('Nothing here')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Select all runs on this page' })).toBeDisabled();
  });

  it('renders run details, missing values and compact density', async () => {
    const runs = [
      generateTestRun({
        id: 'populated',
        name: 'Run A',
        status: RunStatus.ARCHIVED,
        program: 'mAb-1',
        site: 'Basel',
        startTime: new Date(2024, 0, 15, 12),
        durationHours: 36,
      }),
      generateTestRun({
        id: 'missing',
        name: 'Run B',
        startTime: undefined,
        endTime: undefined,
        durationHours: undefined,
      }),
    ];
    const { rerender } = await renderWithProviders(
      <RunsTable runs={runs} onSelectionChange={vi.fn()} groupBy="none" />
    );
    const [populated, missing] = dataRows();
    const cells = within(populated).getAllByRole('cell');
    expect(cells[1]).toHaveTextContent('Run A');
    expect(cells[1]).toHaveTextContent('mAb-1 · Basel');
    expect(cells[2]).toHaveTextContent('Archived');
    expect(cells[3]).toHaveTextContent('15 Jan 2024');
    expect(cells[4]).toHaveTextContent('36 h');
    expect(
      within(missing)
        .getAllByRole('cell')
        .slice(3, 5)
        .map((cell) => cell.textContent)
    ).toEqual(['--', '--']);
    expect(populated).toHaveClass('h-[38px]');

    rerender(
      <RunsTable runs={runs} onSelectionChange={vi.fn()} groupBy="none" density="compact" />
    );
    expect(dataRows()[0]).toHaveClass('h-7');
    expect(screen.getByRole('link', { name: 'Run A' })).toBeInTheDocument();
    expect(screen.queryByText('mAb-1 · Basel')).toBeNull();
  });
});
