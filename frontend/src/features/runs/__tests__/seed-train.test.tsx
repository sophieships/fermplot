import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import { renderPage, serveRunPage } from './run-detail-page';

const runs = ['Run A', 'Flask', 'Production'].map((name, index) => ({
  id: 'run-' + (index + 1),
  name,
  status: 'completed',
  strain: null,
}));
const edit = '/api/runs/{run_id}/seed-links';

it('shows a vial, upstream run and downstream run with their transfer details', async () => {
  const api = serveRunPage();
  api.on('get', '/api/seed-links', {
    runs,
    links: [
      { id: 'a', bank: 'Bank A', lot: 'L3', passage: 0, run_id: 'run-2' },
      { id: 'b', source_run_id: 'run-2', run_id: 'run-1', volume_ml: 15 },
      { id: 'c', source_run_id: 'run-1', run_id: 'run-3' },
    ],
  });
  await renderPage('/runs/run-1', { auth: { role: 'viewer' } });
  await userEvent.click(await screen.findByRole('button', { name: 'Seed train' }));
  expect(await screen.findByText('Bank A · Lot L3 · Passage 0')).toBeVisible();
  expect(screen.getByText('15 mL')).toBeVisible();
  expect(screen.getAllByRole('link', { name: 'Flask' })[0]).toHaveAttribute('href', '/runs/run-2');
  expect(screen.getByRole('link', { name: 'Production' })).toHaveAttribute('href', '/runs/run-3');
  expect(screen.queryByRole('button', { name: 'Unlink' })).toBeNull();
});

it('identifies an ambiguous paste row and sends the corrected transfers together', async () => {
  const user = userEvent.setup();
  const api = serveRunPage();
  api.on('get', '/api/seed-links', { runs: [...runs, { ...runs[1], id: 'other' }], links: [] });
  api.on('post', edit, commandReceipt('run.seed_links.edit', 'run', 'run-1'));
  await renderPage('/runs/run-1', { auth: { role: 'scientist' } });
  await user.click(await screen.findByRole('button', { name: 'Seed train' }));
  await user.click(await screen.findByRole('button', { name: 'Paste links' }));
  const input = screen.getByRole('textbox', { name: /Paste up to/ });
  await user.click(input);
  await user.paste('Run A\tProduction\nFlask\tRun A');
  await user.click(screen.getByRole('radio', { name: 'Correction' }));
  await user.click(screen.getByRole('button', { name: 'Save links' }));
  expect(screen.getByRole('alert')).toHaveTextContent('Row 2 needs unique run names or IDs');
  expect(api.requestsTo('post', edit)).toHaveLength(0);
  await user.clear(input);
  await user.paste('run-2\tRun A\t10\t2026-12-01T15:00Z\nRun A\tProduction');
  await user.click(screen.getByRole('button', { name: 'Save links' }));
  await waitFor(() => expect(api.requestsTo('post', edit)).toHaveLength(1));
  expect(api.requestsTo('post', edit)[0].body).toMatchObject({
    add: [
      {
        source_run_id: 'run-2',
        run_id: 'run-1',
        volume_ml: 10,
        transferred_at: '2026-12-01T15:00Z',
      },
      { source_run_id: 'run-1', run_id: 'run-3', volume_ml: null, transferred_at: null },
    ],
  });
});
