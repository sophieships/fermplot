import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import { toast } from '@/__tests__/toast-mock';
import { renderPage, serveRunPage } from './run-detail-page';

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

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
  expect(screen.queryByRole('button', { name: /^Unlink/ })).toBeNull();
});

it('identifies an ambiguous paste row and sends the corrected transfers together', async () => {
  const user = userEvent.setup();
  const api = serveRunPage();
  api.on('get', '/api/seed-links', {
    runs: [
      runs[0],
      { ...runs[1], id: 'abcdef01-1234' },
      { ...runs[2], name: 'Production\t"A"' },
      { ...runs[1], id: 'other' },
    ],
    links: [],
  });
  api.on('post', edit, { ...commandReceipt('run.seed_links.edit', 'run', 'run-1'), added: 1 });
  await renderPage('/runs/run-1', { auth: { role: 'scientist' } });
  await user.click(await screen.findByRole('button', { name: 'Seed train' }));
  await user.click(await screen.findByRole('button', { name: 'Paste links' }));
  const input = screen.getByRole('textbox', { name: /Paste up to/ });
  await user.click(input);
  await user.paste('Run A\t"Production\t""A"""\nFlask\tRun A');
  await user.click(screen.getByRole('radio', { name: 'Correction' }));
  await user.click(screen.getByRole('button', { name: 'Save links' }));
  expect(screen.getByRole('alert')).toHaveTextContent('Row 2 needs unique run names or IDs');
  expect(api.requestsTo('post', edit)).toHaveLength(0);
  await user.clear(input);
  await user.paste('abcdef01\tRun A\t1.500');
  await user.click(screen.getByRole('button', { name: 'Save links' }));
  expect(screen.getByRole('alert')).toHaveTextContent('Row 1 has an ambiguous volume');
  expect(api.requestsTo('post', edit)).toHaveLength(0);
  await user.clear(input);
  await user.paste('abcdef01\tRun A\t1,5\t2026-12-01T15:00Z\nRun A\t"Production\t""A"""');
  await user.click(screen.getByRole('button', { name: 'Save links' }));
  await waitFor(() => expect(toast.success).toHaveBeenCalledWith('1 already linked, 1 new'));
  expect(api.requestsTo('post', edit)).toHaveLength(1);
  expect(api.requestsTo('post', edit)[0].body).toMatchObject({
    skip_existing: true,
    add: [
      {
        source_run_id: 'abcdef01-1234',
        run_id: 'run-1',
        volume_ml: 1.5,
        transferred_at: '2026-12-01T15:00Z',
      },
      { source_run_id: 'run-1', run_id: 'run-3', volume_ml: null, transferred_at: null },
    ],
  });
});

it('identifies all skipped rows when the entire log was already linked', async () => {
  const user = userEvent.setup();
  const api = serveRunPage();
  api.on('get', '/api/seed-links', { runs, links: [] });
  api.on('post', edit, { ...commandReceipt('run.seed_links.edit', 'run', 'run-1'), added: 0 });
  await renderPage('/runs/run-1', { auth: { role: 'scientist' } });
  await user.click(await screen.findByRole('button', { name: 'Seed train' }));
  await user.click(await screen.findByRole('button', { name: 'Paste links' }));
  await user.click(screen.getByRole('textbox', { name: /Add times when the same two runs/ }));
  await user.paste('Flask\tRun A\nRun A\tProduction');
  await user.click(screen.getByRole('radio', { name: 'Correction' }));
  await user.click(screen.getByRole('button', { name: 'Save links' }));
  await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Rows 1–2 already linked, 0 new'));
});

async function editTrain() {
  const user = userEvent.setup();
  const api = serveRunPage();
  api.on('get', '/api/seed-links', {
    runs: [
      ...runs,
      { ...runs[0], id: 'duplicate' },
      { ...runs[1], id: 'old', name: 'Old flask', status: 'archived' },
    ],
    links: [
      { id: 'bank', bank: 'Bank A', lot: 'A3', passage: 1, run_id: 'run-1' },
      { id: 'old-link', source_run_id: 'old', run_id: 'run-1' },
    ],
  });
  api.on('post', edit, { ...commandReceipt('run.seed_links.edit', 'run', 'run-1'), added: 1 });
  await renderPage('/runs/run-1', { auth: { role: 'scientist' } });
  await user.click(await screen.findByRole('button', { name: 'Seed train' }));
  await screen.findByRole('button', { name: 'Add source run' });
  const submit = async (name = 'Save link') => {
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Cancel' })).toBeNull());
    return api.lastRequest('post', edit).body;
  };
  return { user, submit };
}

it.each([
  ['source', 'Flask', 'run-2', 'run-1'],
  ['recipient', 'Production', 'run-1', 'run-3'],
])(
  'searches for a %s run and returns focus after saving',
  async (direction, name, source, recipient) => {
    const { user, submit } = await editTrain();
    const button = screen.getByRole('button', { name: 'Add ' + direction + ' run' });
    await user.click(button);
    expect(screen.getByRole('combobox')).toHaveFocus();
    await user.keyboard(name + '{Enter}');
    await user.type(screen.getByLabelText('Transfer volume (mL)'), '15');
    expect(await submit()).toMatchObject({
      add: [{ run_id: recipient, source_run_id: source, volume_ml: 15 }],
    });
    expect(button).toHaveFocus();
  }
);

it('records a named bank and passage zero', async () => {
  const { user, submit } = await editTrain();
  await user.click(screen.getByRole('button', { name: 'Add vial or bank' }));
  expect(screen.getByLabelText('Vial or cell bank')).toHaveFocus();
  await user.keyboard('Working bank');
  await user.type(screen.getByLabelText('Lot'), 'R7');
  await user.type(screen.getByLabelText('Passage'), '0');
  expect(await submit()).toMatchObject({
    add: [{ run_id: 'run-1', bank: 'Working bank', lot: 'R7', passage: 0 }],
  });
});

it('names both endpoints before unlinking and explains locked links', async () => {
  const { user, submit } = await editTrain();
  const archived = screen.getByRole('button', { name: /Unlink Old flask/ });
  expect(archived).toBeDisabled();
  expect(archived).toHaveAccessibleDescription('Restore archived runs to change their seed links.');
  const name = 'Unlink Bank A · Lot A3 · Passage 1 from Run A · run-1';
  const unlink = screen.getByRole('button', { name });
  await user.click(unlink);
  expect(screen.getByText(name + '?')).toHaveFocus();
  await user.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(unlink).toHaveFocus();
  await user.click(unlink);
  expect(await submit('Remove link')).toMatchObject({ remove: 'bank' });
});
