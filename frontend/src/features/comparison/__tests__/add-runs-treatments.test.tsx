import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { emptyRunFacets, runListItemFixture } from '@/__tests__/fixtures/run';
import { jsonResponse } from '@/__tests__/json-response';
import { createTestQueryClient } from '@/__tests__/query-client';
import { TestAuthProvider } from '@/__tests__/test-app';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { AddRunsSheet } from '../components/add-runs-sheet';

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: { list: vi.fn(), facets: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);

vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({
      experimentsAPI: { list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiments')>
);

const EXPERIMENT = 'experiment-doe';

afterEach(() => vi.unstubAllGlobals());

it('can add a replicate at 12 treatments and refuses an additional treatment', async () => {
  const rows = Array.from({ length: 14 }, (_, index) =>
    runListItemFixture({
      id: `run-${index + 1}`,
      name: `run_100${index + 1}`,
      experiment_id: EXPERIMENT,
    })
  );
  vi.mocked(experimentsAPI.list).mockResolvedValue({
    experiments: [],
    limit: 200,
    offset: 0,
    total: 0,
  });
  vi.mocked(runsAPI.facets).mockResolvedValue({ total: 14, facets: emptyRunFacets });
  vi.mocked(runsAPI.list).mockResolvedValue({ runs: rows, total: 14, limit: 50, offset: 0 });
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      const treatments = rows.slice(0, 13).map((row, index) => ({
        id: `setpoint-${row.id}`,
        kind: 'planned',
        label: row.name,
        factor_values: [],
        run_ids: index === 0 ? [row.id, rows[13].id] : [row.id],
      }));
      return jsonResponse({ treatments, limit: 200, offset: 0, total: 13 });
    })
  );
  const onApply = vi.fn();
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <TestAuthProvider>
        <AddRunsSheet
          open
          onOpenChange={vi.fn()}
          cohort={rows.slice(0, 12).map(({ id, name }, slot) => ({
            id,
            name,
            slot,
            dash: 0,
            condition: null,
          }))}
          cap={48}
          group="treatment"
          experimentId={EXPERIMENT}
          onApply={onApply}
        />
      </TestAuthProvider>
    </QueryClientProvider>
  );
  const user = userEvent.setup();
  const extra = await screen.findByRole('checkbox', { name: 'run_10013' });
  await waitFor(() => expect(extra).toBeEnabled());
  await user.click(extra);
  expect(
    screen.getByText('Treatment comparisons accept up to 48 runs and 12 treatments.')
  ).toBeVisible();
  expect(extra).not.toBeChecked();
  await user.click(screen.getByRole('checkbox', { name: 'run_10014' }));
  await user.click(screen.getByRole('button', { name: 'Add 1 run' }));
  expect(onApply).toHaveBeenCalledWith([
    'run-1',
    'run-2',
    'run-3',
    'run-4',
    'run-5',
    'run-6',
    'run-7',
    'run-8',
    'run-9',
    'run-10',
    'run-11',
    'run-12',
    'run-14',
  ]);
});
