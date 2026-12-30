import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import { type Reply, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import type { DeclaredSolution } from '@/lib/api/endpoints/run-solutions';
import { RunSolutionsDialog } from '../components/run-solutions-dialog';

const SOLUTIONS = '/api/runs/{run_id}/solutions';
const SOLUTION = '/api/runs/{run_id}/solutions/{solution_id}';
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

const declared = {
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
};

async function open(reply: Reply<typeof declared> = declared) {
  const api = stubApiFetch();
  api.on('get', SOLUTIONS, reply);
  await renderApp(<RunSolutionsDialog runId={runId} open onOpenChange={vi.fn()} />);
  return api;
}

describe('RunSolutionsDialog', () => {
  it('lists the held strengths, missing recipes, and build refusal', async () => {
    await open();

    expect(await screen.findByText('glucose · 0.55 g/g')).toBeVisible();
    expect(screen.getByText('glycerol · 20 g/L')).toBeVisible();
    expect(screen.getByText('Recipe unavailable for Stock B.')).toBeVisible();
    expect(screen.getByText('The stock unit could not be resolved.')).toBeVisible();
  });

  it('names the solutions that prevent removing a stock', async () => {
    const api = await open();
    api.on(
      'delete',
      SOLUTION,
      refusal(409, {
        code: 'solution_in_use',
        message: 'This stock is in use.',
        named_by: ['Feed A', 'Medium B'],
      })
    );

    await userEvent.click(await screen.findByRole('button', { name: 'Remove Stock A' }));
    await userEvent.click(screen.getByRole('button', { name: 'Remove solution' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Used by Feed A, Medium B.');
  });

  it('confirms a removal, then returns to the updated list', async () => {
    const api = await open();
    api.on('delete', SOLUTION, () => {
      api.on('get', SOLUTIONS, { run_id: runId, solutions: [] });
      return commandReceipt('run.solution.remove', 'run_solution', stock.id, '2');
    });

    await userEvent.click(await screen.findByRole('button', { name: 'Remove Stock A' }));
    expect(api.requestsTo('delete', SOLUTION)).toHaveLength(0);
    await userEvent.click(screen.getByRole('button', { name: 'Remove solution' }));

    expect(await screen.findByText('No solutions declared.')).toBeVisible();
    await waitFor(() => expect(screen.queryByText('Stock A')).not.toBeInTheDocument());
    const { pathParams, headers } = api.lastRequest('delete', SOLUTION);
    expect(pathParams).toEqual({ run_id: runId, solution_id: stock.id });
    expect(headers.get('Idempotency-Key')).toMatch(/^ui-/);
  });
});
