import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import { renderWithProviders as render } from '@/__tests__/test-utils';
import { type DeclaredSolution, runSolutionsAPI } from '@/lib/api/endpoints/run-solutions';
import { APIError } from '@/lib/api/errors';
import { RunActionsMenu } from '../components/run-actions-menu';
import { RunSolutionsDialog } from '../components/run-solutions-dialog';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace' }),
}));

vi.mock(
  '@/lib/api/endpoints/run-solutions',
  () =>
    ({
      runSolutionsAPI: { list: vi.fn(), declare: vi.fn(), replace: vi.fn(), remove: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/run-solutions')>
);

const runId = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const stock: DeclaredSolution = {
  id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
  declaration: { name: 'Stock A', lines: [] },
  channel: null,
  holds: { per_gram: { glucose: 0.55 }, per_liter: { glycerol: 20 }, without_recipe: ['Stock B'] },
  not_built: null,
  additions: [],
  actor_name: 'Scientist',
  declared_at: '2026-12-02T09:00:00Z',
};

async function open() {
  const user = userEvent.setup();
  await render(<RunSolutionsDialog runId={runId} open onOpenChange={vi.fn()} />);
  await screen.findByRole('heading', { name: 'Stock A' });
  return user;
}

describe('RunSolutionsDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(runSolutionsAPI.list).mockResolvedValue({
      run_id: runId,
      solutions: [
        stock,
        {
          ...stock,
          id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
          declaration: { name: 'Stock B', lines: [] },
          holds: null,
          not_built: { code: 'solution_unit', message: 'The stock unit could not be resolved.' },
        },
      ],
    });
  });

  it('lists the held strengths, missing recipes, and build refusal', async () => {
    await open();

    expect(screen.getByText('glucose · 0.55 g/g')).toBeVisible();
    expect(screen.getByText('glycerol · 20 g/L')).toBeVisible();
    expect(screen.getByText('Recipe unavailable for Stock B.')).toBeVisible();
    expect(screen.getByText('The stock unit could not be resolved.')).toBeVisible();
  });

  it('reports a failed solutions read and reads again on retry', async () => {
    vi.mocked(runSolutionsAPI.list).mockRejectedValueOnce(
      new APIError(500, 'Server Error', { detail: 'Solutions are offline.' })
    );
    await render(<RunSolutionsDialog runId={runId} open onOpenChange={vi.fn()} />);

    expect(await screen.findByRole('alert')).toHaveTextContent('Solutions are offline.');
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByRole('heading', { name: 'Stock A' })).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('names the solutions that prevent removing a stock', async () => {
    vi.mocked(runSolutionsAPI.remove).mockRejectedValue(
      new APIError(409, 'Conflict', {
        detail: {
          code: 'solution_in_use',
          message: 'This stock is in use.',
          named_by: ['Feed A', 'Medium B'],
        },
      })
    );
    const user = await open();

    await user.click(screen.getByRole('button', { name: 'Remove Stock A' }));
    expect(runSolutionsAPI.remove).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Remove solution' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Used by Feed A, Medium B.');
    expect(runSolutionsAPI.remove).toHaveBeenCalledWith(
      runId,
      'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
      expect.stringMatching(/^ui-/)
    );
  });

  it('returns to the updated list after removal', async () => {
    vi.mocked(runSolutionsAPI.remove).mockImplementation(async () => {
      vi.mocked(runSolutionsAPI.list).mockResolvedValue({ run_id: runId, solutions: [] });
      return {
        receipt_id: 'receipt',
        operation: 'run.solution.remove',
        idempotency_key: 'key',
        status_code: 200,
        committed_at: '2026-12-02T09:30:00Z',
        result: { kind: 'run_solution', id: stock.id, data_revision: '2' },
      };
    });
    const user = await open();

    await user.click(screen.getByRole('button', { name: 'Remove Stock A' }));
    await user.click(screen.getByRole('button', { name: 'Remove solution' }));

    expect(await screen.findByText('No solutions declared.')).toBeVisible();
    await waitFor(() => expect(screen.queryByText('Stock A')).not.toBeInTheDocument());
  });

  it('disables the menu item for a viewer and explains the required role', async () => {
    const user = userEvent.setup();
    await render(
      <RunActionsMenu
        run={runDetailFixture({ id: runId })}
        workspaceRole="viewer"
        onArchived={vi.fn()}
      />
    );
    await user.click(screen.getByRole('button', { name: 'More run actions' }));

    expect(screen.getByRole('menuitem', { name: 'Solutions' })).toHaveAttribute(
      'aria-disabled',
      'true'
    );
    expect(
      screen.getByText('Editing solutions needs the scientist role in this workspace.')
    ).toBeVisible();
    expect(runSolutionsAPI.list).not.toHaveBeenCalled();
  });
});
