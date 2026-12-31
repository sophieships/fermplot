import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import {
  dataRows,
  generateTestRuns,
  renderWithProviders,
  runCheckbox,
} from '@/__tests__/test-utils';
import { RunsTable } from '../components/runs-table';
import { groupByExperiment, groupData } from '../lib/grouping';

const runs = generateTestRuns(4).map((run, index) => ({
  ...run,
  experimentId: [
    'ffffffff-1111-4222-8333-444444444444',
    'ffffffff-1111-4222-8333-444444444444',
    'aaaaaaaa-2222-4333-8444-555555555555',
    undefined,
  ][index],
}));

it('groups runs of no experiment together, apart from the named ones', () => {
  const [first, ...rest] = generateTestRuns(3);
  const grouped = groupByExperiment(
    [
      { ...first, experimentId: 'exp-1' },
      ...rest.map((run) => ({ ...run, experimentId: undefined })),
    ],
    new Set()
  );

  const headers = grouped.filter((row) => row.rowType === 'group');
  expect(headers.map((row) => [row.groupKey, row.groupCount])).toEqual(
    expect.arrayContaining([
      ['experiment-exp-1', 1],
      ['experiment-no-experiment', 2],
    ])
  );
  expect(headers).toHaveLength(2);
});

describe('RunsTable grouping', () => {
  it('names each group, keeps its selected rows, and expands from the keyboard', async () => {
    const user = userEvent.setup();
    const onSelectionChange = vi.fn();
    await renderWithProviders(
      <RunsTable
        runs={runs}
        selectedRunIds={new Set([runs[0].id])}
        onSelectionChange={onSelectionChange}
        groupBy="experiment"
        experimentNames={new Map([[runs[0].experimentId!, 'Glucose feed screen']])}
      />
    );

    const group = screen.getByRole('button', { name: 'Glucose feed screen 2 runs here' });
    expect(screen.getByRole('button', { name: 'aaaaaaaa 1 run here' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'No experiment 1 run here' })).toBeInTheDocument();
    expect(dataRows().map((row) => row.id)).toEqual(runs.map((run) => `runs-row-${run.id}`));
    const region = document.getElementById(group.getAttribute('aria-controls')!);
    expect(region).not.toBeNull();
    expect(group.closest('td')).toHaveAttribute('colspan', '9');
    expect(within(group.closest('tr')!).queryByRole('checkbox')).toBeNull();
    expect(runCheckbox(runs[0].name)).toBeChecked();

    group.focus();
    await user.keyboard('{Enter}');
    expect(group).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('checkbox', { name: `Select ${runs[0].name}` })).toBeNull();
    expect(dataRows()).toHaveLength(2);
    await user.keyboard('{Enter}');
    expect(group).toHaveAttribute('aria-expanded', 'true');
    expect(runCheckbox(runs[0].name)).toBeChecked();
    await user.click(runCheckbox(runs[1].name));
    expect(onSelectionChange).toHaveBeenLastCalledWith(new Set([runs[0].id, runs[1].id]));
  });

  it('switches between flat and grouped rows without dropping data', async () => {
    const { rerender } = await renderWithProviders(
      <RunsTable runs={runs} onSelectionChange={vi.fn()} groupBy="none" />
    );
    expect(screen.queryAllByRole('button', { expanded: true })).toHaveLength(0);
    expect(dataRows()).toHaveLength(4);

    rerender(<RunsTable runs={runs} onSelectionChange={vi.fn()} groupBy="experiment" />);
    expect(screen.getAllByRole('button', { expanded: true })).toHaveLength(3);
    expect(dataRows()).toHaveLength(4);
    rerender(<RunsTable runs={runs} onSelectionChange={vi.fn()} groupBy="none" />);
    expect(screen.queryAllByRole('button', { expanded: true })).toHaveLength(0);
    expect(dataRows()).toHaveLength(4);
  });

  it.each(['program', 'site'] as const)(
    'sorts %s groups alphabetically with missing values last',
    (field) => {
      const records = runs.map((run, index) => ({
        ...run,
        [field]: [undefined, 'Zurich', 'Basel', undefined][index],
      }));
      for (const ordered of [records, [...records.slice(1), records[0]]]) {
        const grouped = groupData(ordered, field, new Set([`${field}-Basel`]));
        expect(
          grouped
            .filter((row) => row.rowType === 'group')
            .map((row) => [row.groupName, row.groupCount])
        ).toEqual([
          ['Basel', 1],
          ['Zurich', 1],
          [`No ${field}`, 2],
        ]);
        expect(grouped.filter((row) => row.rowType === 'data').map((row) => row.data?.id)).toEqual([
          runs[2].id,
        ]);
      }
    }
  );

  it('preserves flat input order and handles an empty group selection', () => {
    expect(
      groupData(runs, 'none', new Set()).map((row) => [row.data?.id, row.originalIndex])
    ).toEqual(runs.map((run, index) => [run.id, index]));
    expect(groupData([], 'experiment', new Set())).toEqual([]);
  });
});
