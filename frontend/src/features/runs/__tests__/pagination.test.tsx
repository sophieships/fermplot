import { screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { dataRows, generateTestRun, renderWithProviders } from '@/__tests__/test-utils';
import { RunStatus } from '@/lib/run-status';
import { RunsTable } from '../components/runs-table';

describe('RunsTable pages', () => {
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

    rerender(
      <RunsTable runs={runs} onSelectionChange={vi.fn()} groupBy="none" density="compact" />
    );
    expect(screen.getByRole('link', { name: 'Run A' })).toBeInTheDocument();
    expect(screen.queryByText('mAb-1 · Basel')).toBeNull();
  });
});
