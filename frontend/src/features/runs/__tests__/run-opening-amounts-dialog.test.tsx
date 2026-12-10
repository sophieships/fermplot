import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import { jsonResponse } from '@/__tests__/json-response';
import { renderWithProviders as render } from '@/__tests__/test-utils';
import { RunActionsMenu } from '../components/run-actions-menu';
import { RunOpeningAmountsDialog } from '../components/run-opening-amounts-dialog';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace' }),
}));

const runId = 'run-1';
const path = `/api/runs/${runId}/opening-amounts`;
const declaration = {
  id: 'declaration',
  species: 'product',
  reason: 'Absent from the starting medium.',
  actor_name: 'Scientist',
  declared_at: '2026-12-02T09:00:00Z',
};

afterEach(() => vi.unstubAllGlobals());

it('removes a declaration through run actions and refreshes the list', async () => {
  const user = userEvent.setup();
  let rows = [declaration];
  const remove = vi.fn();
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>(async (input, init) => {
      const { pathname } = new URL(String(input));
      if (pathname === path && init?.method === 'GET') return jsonResponse(rows);
      if (pathname === `${path}/product` && init?.method === 'DELETE') {
        const key = new Headers(init.headers).get('Idempotency-Key');
        remove(key);
        rows = [];
        return jsonResponse({
          receipt_id: 'receipt',
          operation: 'run.opening_amount.remove',
          idempotency_key: key,
          status_code: 200,
          committed_at: '2026-12-02T09:30:00Z',
          result: { kind: 'run', id: runId, data_revision: '3' },
        });
      }
      throw new Error(`Unexpected request ${pathname}`);
    })
  );
  await render(
    <RunActionsMenu
      run={runDetailFixture({ id: runId })}
      workspaceRole="scientist"
      onArchived={vi.fn()}
    />
  );
  await user.click(screen.getByRole('button', { name: 'More run actions' }));
  await user.click(screen.getByRole('menuitem', { name: 'Opening amounts' }));
  await user.click(await screen.findByRole('button', { name: 'Remove product declaration' }));
  expect(
    screen.getByRole('heading', { name: 'Remove the product zero declaration?' })
  ).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Remove declaration' }));
  await screen.findByRole('heading', { name: 'Opening amounts' });
  expect(remove).toHaveBeenCalledOnce();
  expect(remove).toHaveBeenCalledWith(expect.stringMatching(/\S/));
  expect(screen.queryByText(declaration.reason)).toBeNull();
});

it.each([
  [
    { code: 'inoculation_event_missing', inoculation_event_count: 0 },
    'No inoculation event is recorded for this run.',
  ],
  [
    { code: 'inoculation_event_missing', inoculation_event_count: 1 },
    'The inoculation event needs a time on the run clock.',
  ],
  [
    { code: 'inoculation_event_missing', inoculation_event_count: 2 },
    'This run has 2 inoculation events. Exactly one is required.',
  ],
  [
    { code: 'opening_amount_missing', species: 'product' },
    'No opening assay in the window or zero declaration for this species.',
  ],
])('shows the reason recorded by the opening check (%j)', async (detail, message) => {
  const user = userEvent.setup();
  const check = vi.fn();
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>(async (input) => {
      const url = new URL(String(input));
      if (url.pathname !== path) throw new Error(`Unexpected request ${url.pathname}`);
      const species = url.searchParams.get('check_species');
      if (!species) return jsonResponse([]);
      check(species);
      return jsonResponse({ detail }, { status: 409 });
    })
  );
  await render(<RunOpeningAmountsDialog runId={runId} canEdit onClose={vi.fn()} />);
  await user.type(screen.getByRole('textbox', { name: 'Species code' }), 'product');
  await user.click(screen.getByRole('button', { name: 'Check opening' }));
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent(message));
  expect(check).toHaveBeenCalledWith('product');
  expect(screen.getByRole('button', { name: 'Declare zero' })).toBeDisabled();
});
