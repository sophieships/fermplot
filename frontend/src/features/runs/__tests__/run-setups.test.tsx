import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import { inTurn, refusal, typedResponse } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { SetupPreview } from '@/lib/api/endpoints/run-setups';
import { renderPage, serveRunPage } from './run-detail-page';
import { preloadRunsTable } from './runs-table-preload';
import { renderRuns, runNamed, serveRuns } from './runs-view-fixtures';

vi.mock('lean-qr', () => ({ generate: () => ({ toCanvas: vi.fn() }) }));
vi.mock('sonner', () => import('@/__tests__/toast-mock'));
preloadRunsTable();

const template: SetupPreview = {
  name: 'Trial',
  revision: '2',
  next_number: '4',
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

it('prints the assigned run, plan, settings and incoming seed on one vessel sheet', async () => {
  const study = experimentFixture({ name: 'Feed trial' });
  const api = serveRunPage(
    runDetailFixture({
      name: 'F3',
      data_revision: '2',
      experiment_id: study.id,
      metadata: { planned_sampling_times: '2 h, 6 h' },
    })
  );
  api.on('get', '/api/runs/{run_id}/setup', {
    ...template,
    name: 'F3',
    source: { ...template.source, id: 'run-1', kind: 'run' },
    setup: { ...template.setup, design_conditions: ['Glucose = 8 g/L', 'pH = 7.2'] },
  });
  api.on('get', '/api/experiments/{experiment_id}', study);
  api.on(
    'get',
    '/api/experiments/{experiment_id}/design-units',
    typedResponse(
      {
        total: 1,
        limit: 200,
        offset: 0,
        units: [
          {
            id: 'unit',
            label: 'Trial 04',
            position: 4,
            current_run_id: 'run-1',
            sample_role: 'treatment',
            design_role: 'unspecified',
            replicate_kind: 'unspecified',
            block_label: null,
            replicate_group: null,
            placement: null,
            note: null,
            retired_at: null,
          },
        ],
      },
      { headers: { ETag: '"experiment:' + study.id + ':1"' } }
    )
  );
  api.on('get', '/api/seed-links', {
    runs: [{ id: 'seed', name: 'Flask 6', strain: null, status: 'completed' }],
    links: [{ id: 'transfer', run_id: 'run-1', source_run_id: 'seed', volume_ml: 25 }],
  });
  await renderPage('/runs/run-1');
  await userEvent.click(await screen.findByRole('button', { name: 'Print vessel sheets' }));
  const sheet = within(await screen.findByRole('article'));
  expect(sheet.getByRole('heading', { name: 'F3' })).toBeVisible();
  for (const [label, value] of [
    ['Vessel', 'Bench 3'],
    ['Experiment', 'Feed trial'],
    ['Planned unit', 'Trial 04'],
    ['Planned factors', 'Glucose = 8 g/L / pH = 7.2'],
    ['Temperature (°C)', '32'],
    ['pH', '7'],
    ['Agitation (rpm)', '250'],
    ['Seed', 'Flask 6 · 25 mL'],
    ['Sampling times', '2 h, 6 h'],
    ['Planned feeds', 'Glucose at 4 h'],
  ])
    expect(sheet.getByText(label).nextElementSibling).toHaveTextContent(value);
});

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
  expect(
    screen.getByText(
      /declared volume and gas sources, calibrations, opening amounts and solution lots/
    )
  ).toBeVisible();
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

it('continues numbered runs and checks an ambiguous paste in One run and Save as template', async () => {
  const user = userEvent.setup();
  const api = serveRunPage();
  api.on('get', '/api/runs/{run_id}/setup', {
    ...template,
    name: 'Trial 03',
    source: { ...template.source, kind: 'run', id: 'run-1' },
  });
  await renderPage('/runs/run-1', { auth: { role: 'scientist' } });
  await user.click(await screen.findByRole('button', { name: 'New run like this one' }));
  expect(await screen.findByLabelText('Run name')).toHaveValue('Trial 04');
  const speed = screen.getByLabelText('Agitation (rpm)');
  await user.click(speed);
  await user.paste('1.200');
  expect(speed).toHaveAccessibleDescription(/1.2 or 1200/);
  expect(screen.getByRole('button', { name: 'Create run' })).toBeDisabled();
  await user.click(screen.getByText('Save as template'));
  const save = screen.getByRole('button', { name: 'Save template' });
  expect(save).toBeDisabled();
  await user.click(speed);
  await user.paste('1200,5');
  expect(speed).toHaveValue('1200.5');
  expect(save).toBeEnabled();
});

it('grows a batch from Excel, marks the invalid cell and sends the visible run names', async () => {
  const user = userEvent.setup();
  const api = serveRuns(runNamed('Earlier'));
  api.on('get', '/api/run-templates', [template]);
  api.on('post', '/api/runs', {
    ...commandReceipt('run.start', 'run', 'new'),
    run_ids: ['new', 'second', 'third'],
  });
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
  expect(screen.getByText('Trial 06')).toBeVisible();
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
      name: `Trial 0${i + 4}`,
      temperature_c,
      ph: [7.2, 7, 6.8][i],
    })),
  });
});

it('keeps quoted Excel cells together and asks about ambiguous numbers before creating runs', async () => {
  const user = userEvent.setup();
  const api = serveRuns(runNamed('Earlier'));
  api.on('get', '/api/run-templates', [template]);
  api.on('post', '/api/runs', {
    ...commandReceipt('run.start', 'run', 'new'),
    run_ids: ['new', 'second', 'third'],
  });
  await renderRuns();
  await user.click(await screen.findByRole('button', { name: 'Run templates' }));
  await user.click(await screen.findByText('Many runs'));
  await user.click(screen.getByLabelText('Temperature (°C), run 1'));
  await user.paste(
    '30,5\t7\t1.200\t"M9\nwith ""A""\tand B"\tK-12\r\n33\t7\t1,200\tLB\tK-13\r\n\t\t\t\t\r\n\r\n'
  );
  const speed = screen.getByLabelText('Agitation (rpm), run 1');
  const temp = screen.getByLabelText('Temperature (°C), run 1');
  expect(screen.getByLabelText('Medium, run 1')).toHaveValue('M9\nwith "A"\tand B');
  expect(screen.getByLabelText('Strain, run 2')).toHaveValue('K-13');
  expect(speed).toHaveAccessibleDescription(/1.2 or 1200/);
  expect(temp).toHaveValue('30.5');
  const submit = screen.getByRole('button', { name: 'Create 2 runs' });
  expect(submit).toBeDisabled();
  const second = screen.getByLabelText('Agitation (rpm), run 2');
  expect(second).toHaveAccessibleDescription(/1.2 or 1200/);
  await user.clear(second);
  await user.type(second, '900');
  await user.clear(speed);
  await user.type(speed, '1200');
  await user.click(submit);
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(api.lastRequest('post', '/api/runs').body).toMatchObject({
    runs: [
      { temperature_c: 30.5, agitation_rpm: 1200, medium: 'M9\nwith "A"\tand B' },
      { temperature_c: 33, agitation_rpm: 900, medium: 'LB' },
    ],
  });
});

it('keeps typed values and their original digest through failed and successful refreshes', async () => {
  const user = userEvent.setup();
  const api = serveRuns(runNamed('Earlier'));
  const newer = {
    ...template,
    revision: '3',
    source: { ...template.source, digest: 'b'.repeat(64) },
  };
  api.on('get', '/api/run-templates', inTurn([template], refusal(503, 'Unavailable'), [newer]));
  api.on(
    'post',
    '/api/run-templates',
    refusal(409, { code: 'run_setup_changed', message: 'Reopen the template.' })
  );
  const { queryClient } = await renderRuns();
  await user.click(await screen.findByRole('button', { name: 'Run templates' }));
  await user.click(await screen.findByText('Many runs'));
  await user.click(screen.getByLabelText('Temperature (°C), run 1'));
  await user.paste('30\r\n33\r\n37\r\n');
  for (let i = 0; i < 2; i++) {
    await act(() => queryClient.refetchQueries({ queryKey: ['run-setup'] }));
    expect(screen.getByLabelText('Temperature (°C), run 3')).toHaveValue('37');
  }
  await user.click(screen.getByText('Edit template'));
  await user.type(screen.getByLabelText('Medium'), ' A');
  await user.click(screen.getByRole('button', { name: 'Save template' }));
  expect(await screen.findByText('Reopen the template.')).toBeVisible();
  expect(api.lastRequest('post', '/api/run-templates').body).toMatchObject({
    source: template.source,
    fields: { medium: 'M9 A' },
  });
});

it('deletes only the confirmed template revision', async () => {
  const user = userEvent.setup();
  const api = serveRuns(runNamed('Earlier'));
  api.on('get', '/api/run-templates', [template]);
  const path = '/api/run-templates/{template_id}';
  api.on('delete', path, {
    ...commandReceipt('run_template.delete', 'run_template', template.source.id),
    result: { kind: 'run_template', id: template.source.id, record_revision: template.revision },
  });
  await renderRuns();
  await user.click(await screen.findByRole('button', { name: 'Run templates' }));
  await user.click(await screen.findByText('Edit template'));
  await user.click(screen.getByRole('button', { name: 'Delete template' }));
  expect(api.requestsTo('delete', path)).toHaveLength(0);
  await user.click(
    within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Delete template' })
  );
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  const request = api.lastRequest('delete', path);
  expect(request.pathParams.template_id).toBe(template.source.id);
  expect(request.query.get('digest')).toBe(template.source.digest);
});

it('uses reordered headers, marks cleared fields and lets the scientist correct a paste', async () => {
  const api = serveRuns(runNamed('Earlier'));
  api.on('get', '/api/run-templates', [template]);
  const user = userEvent.setup();
  await renderRuns();
  await user.click(await screen.findByRole('button', { name: 'Run templates' }));
  await user.click(await screen.findByText('Many runs'));
  await user.click(screen.getByLabelText('Medium, run 1'));
  await user.paste('Strain\tMedium\r\nA\tLB\r\nB\t\r\nC\tM9\r\nD\tLB\r\n');
  expect(screen.getByText(/First row used as column headers/)).toBeVisible();
  expect(screen.getByLabelText('Strain, run 1')).toHaveValue('A');
  expect(screen.getByLabelText('Medium, run 2')).toHaveAttribute('placeholder', 'Empty');
  expect(screen.getByLabelText('Temperature (°C), run 2')).toHaveValue('32');
  expect(screen.getByRole('button', { name: 'Create 4 runs' })).toBeEnabled();
  await user.paste('Medium\tStrain\r\nM9\tE\r\nM9\tF\r\nLB\tG\r\n');
  expect(screen.getByRole('button', { name: 'Create 3 runs' })).toBeEnabled();
  expect(screen.getByLabelText('Strain, run 1')).toHaveValue('E');
  await user.click(screen.getByRole('button', { name: 'Undo paste' }));
  expect(screen.getByLabelText('Strain, run 4')).toHaveValue('D');
  await user.click(screen.getByRole('button', { name: 'Remove run 2' }));
  expect(screen.getByLabelText('Strain, run 2')).toHaveValue('C');
  expect(screen.getByRole('button', { name: 'Create 3 runs' })).toBeEnabled();
});

it('explains which factors apply on a setup run assigned to an experiment', async () => {
  const study = experimentFixture();
  const run = runDetailFixture({
    experiment_id: study.id,
    metadata: { planned_metrics: [], ph: 7 },
  });
  const api = serveRunPage(run);
  api.on('get', '/api/experiments/{experiment_id}', study);
  await renderPage('/runs/run-1');
  expect(
    await screen.findByText('Experiment factors take precedence over setup targets in analysis.')
  ).toBeVisible();
});

it('shows the planned pH beside the copied setting and creates the reviewed draft only once after a lost reply', async () => {
  const user = userEvent.setup();
  const api = serveRunPage();
  const exp = experimentFixture({ planned_unit_count: 1 });
  const page = { limit: 200, offset: 0, total: 1 };
  const headers = { ETag: '"experiment:' + exp.id + ':1"' };
  const factor = { id: 'ph', kind: 'numeric' as const, name: 'pH', position: 1, retired_at: null };
  const version = {
    ...factor,
    id: 'v1',
    version: 1,
    unit_id: null,
    dimensionless: true,
    levels: null,
  };
  const unit = {
    id: 'unit',
    label: 'Bench',
    position: 1,
    sample_role: 'treatment',
    design_role: 'unspecified',
    replicate_kind: 'unspecified',
    block_label: null,
    replicate_group: null,
    placement: null,
    note: null,
    retired_at: null,
    current_run_id: null,
  };
  const source = { ...template.source, kind: 'run' as const, id: 'run-1' };
  api.on('get', '/api/runs/{run_id}/setup', { ...template, source });
  api.on('get', '/api/seed-links', {
    runs: [{ id: 'run-1', name: 'Trial', strain: 'K-12', status: 'completed' }],
    links: [],
  });
  api.on('get', '/api/vessels', { items: [], next_cursor: null });
  api.on('get', '/api/run-templates', []);
  api.on('get', '/api/experiments', { ...page, experiments: [exp] });
  api.on('get', '/api/experiments/{experiment_id}', exp);
  api.on('get', '/api/units', []);
  api.on('get', '/api/metrics/{code}', ({ pathParams: { code } }) => metricFixture(code, code));
  api.on(
    'get',
    '/api/experiments/{experiment_id}/design-units',
    typedResponse({ ...page, units: [unit] }, { headers })
  );
  api.on(
    'get',
    '/api/experiments/{experiment_id}/factors',
    typedResponse({ ...page, factors: [{ ...factor, active_version: version }] }, { headers })
  );
  api.on(
    'get',
    '/api/experiments/{experiment_id}/conditions',
    typedResponse(
      {
        ...page,
        assignments: [
          {
            id: 'cell',
            unit_id: 'unit',
            factor_id: 'ph',
            factor_version: version,
            kind: 'planned' as const,
            value_numeric: '7.2',
            value_categorical: null,
            actor: 'Scientist',
            actor_principal_id: null,
            created_at: exp.created_at,
            reason: null,
            provenance: null,
          },
        ],
      },
      { headers }
    )
  );
  api.on(
    'post',
    '/api/runs',
    inTurn(refusal(503, 'Unavailable'), {
      ...commandReceipt('run.start', 'run', 'new'),
      run_ids: ['new'],
    })
  );
  await renderPage('/runs/run-1', { auth: { role: 'scientist' } });
  await user.click(await screen.findByRole('button', { name: 'New run like this one' }));
  await user.click(await screen.findByText('Plan follow-ups'));
  await user.selectOptions(await screen.findByRole('combobox', { name: 'Experiment' }), exp.id);
  expect(await screen.findByText('The first assignment starts this experiment.')).toBeVisible();
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByText('7')).toBeVisible();
  const copy = dialog.getByRole('checkbox', { name: 'Copy as a new treatment unit' });
  await user.click(copy);
  const ph = dialog.getByLabelText('Planned pH');
  await user.clear(ph);
  await user.type(ph, '7.4');
  expect(ph).toHaveValue('7.4');
  await user.click(copy);
  expect(dialog.getByText('7.2')).toBeVisible();
  expect(dialog.getByText('glucose (g/L)')).toBeVisible();
  await user.type(dialog.getByLabelText('Tags · one per line'), '{end}{enter}reviewed');
  await user.click(dialog.getByRole('button', { name: 'Create 1 draft' }));
  await user.click(await dialog.findByRole('button', { name: 'Retry' }));
  expect(await dialog.findByText('Print vessel sheets')).toBeVisible();
  const requests = api.requestsTo('post', '/api/runs');
  expect(requests[0].body).toMatchObject({
    runs: [{ ph: 7.2, tags: ['pilot', 'reviewed'], assignment: { unit_id: 'unit', source } }],
  });
  expect(requests[1].headers.get('Idempotency-Key')).toBe(
    requests[0].headers.get('Idempotency-Key')
  );
});
