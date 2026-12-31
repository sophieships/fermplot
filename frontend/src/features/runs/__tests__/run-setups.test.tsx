import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import type { SetupPreview } from '@/lib/api/endpoints/run-setups';
import { renderPage, serveRunPage } from './run-detail-page';
import { preloadRunsTable } from './runs-table-preload';
import { renderRuns, runNamed, serveRuns } from './runs-view-fixtures';

vi.mock('sonner', () => import('@/__tests__/toast-mock'));
preloadRunsTable();

const template: SetupPreview = {
  name: 'Trial',
  revision: '2',
  source: { kind: 'run_template', id: 'template-1', digest: 'a'.repeat(64) },
  vessel: 'Bench 3',
  setup: {
    organism_code: 'escherichia_coli',
    operation_mode: 'fed_batch',
    timezone: 'UTC',
    fields: {
      temperature_c: 32,
      ph: 7,
      agitation_rpm: 250,
      medium: 'M9',
      strain: 'K-12',
      tags: ['pilot'],
      planned_feeds: 'Glucose at 4 h',
    },
    metrics: ['glucose (g/L)'],
    design_conditions: ['pH = 7.2'],
    recipes: {
      feed: {
        name: 'Feed A',
        lines: [{ kind: 'species', species: 'glucose', value: 500, unit: 'g/L' }],
      },
    },
  },
};

it('previews the reusable settings and saves a named template without sending execution data', async () => {
  const user = userEvent.setup();
  const api = serveRunPage();
  const source = { ...template.source, kind: 'run' as const, id: 'run-1' };
  api.on('get', '/api/runs/{run_id}/setup', { ...template, source });
  api.on('post', '/api/run-templates', {
    ...commandReceipt('run_template.save', 'run_template', 'template-1'),
    result: { kind: 'run_template', id: 'template-1', record_revision: '1' },
  });
  await renderPage('/runs/run-1', { auth: { role: 'scientist' } });
  await user.click(await screen.findByRole('button', { name: 'New run like this one' }));
  expect(await screen.findByText('Bench 3')).toBeVisible();
  expect(screen.getByText('glucose (g/L)')).toBeVisible();
  expect(screen.getByText(/readings, events, additions, notes/)).toBeVisible();
  expect(screen.getByText(/factors take precedence/)).toBeVisible();
  await user.click(screen.getByText('Recipe details'));
  expect(screen.getByText(/glucose 500 g\/L/)).toBeVisible();
  await user.click(screen.getByText('Save as template'));
  await user.type(screen.getByLabelText('Template name'), ' A');
  await user.click(screen.getByRole('button', { name: 'Save template' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(api.lastRequest('post', '/api/run-templates').body).toEqual({
    source,
    name: 'Trial A',
    fields: template.setup.fields,
  });
});

it('grows a batch from Excel, marks the invalid cell and sends the visible run names', async () => {
  const user = userEvent.setup();
  const api = serveRuns(runNamed('Earlier'));
  api.on('get', '/api/run-templates', [template]);
  api.on('post', '/api/runs', commandReceipt('run.start', 'run', 'new'));
  await renderRuns();
  await user.click(await screen.findByRole('button', { name: 'Run templates' }));
  await user.click(await screen.findByText('Many runs'));
  await user.click(screen.getByLabelText('Temperature (°C), run 1'));
  await user.paste('30\t7.2\t250\tM9\tK12\textra');
  expect(screen.getByLabelText('Temperature (°C), run 1')).toHaveAccessibleDescription(
    /Too many columns/
  );
  expect(screen.getByRole('button', { name: 'Create 2 runs' })).toBeDisabled();
  await user.paste('30\t7.2\r\n33\t19\r\n37\t6.8\r\n');
  const invalid = screen.getByLabelText('pH, run 2');
  expect(invalid).toHaveAttribute('aria-invalid', 'true');
  expect(invalid).toHaveAccessibleDescription('Enter 0 to 14.');
  const submit = screen.getByRole('button', { name: 'Create 3 runs' });
  expect(submit).toBeDisabled();
  expect(screen.getByText('Trial 03')).toBeVisible();
  await user.clear(invalid);
  await user.type(invalid, '7');
  await user.click(submit);
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  const request = api.lastRequest('post', '/api/runs');
  expect(request.headers.get('Idempotency-Key')).toMatch(/^ui-/);
  expect(request.body).toEqual({
    source: template.source,
    runs: [30, 33, 37].map((temperature_c, i) => ({
      ...template.setup.fields,
      name: `Trial 0${i + 1}`,
      temperature_c,
      ph: [7.2, 7, 6.8][i],
    })),
  });
});
