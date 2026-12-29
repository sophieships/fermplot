import { render as renderComponent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import {
  type ApiFetchStub,
  deferredReply,
  inTurn,
  refusal,
  stubApiFetch,
} from '@/__tests__/fetch-stub';
import { testQueryWrapper } from '@/__tests__/query-client';
import { chooseOption } from '@/__tests__/select-option';
import { renderApp as render } from '@/__tests__/test-app';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { DeclaredVolume, VolumeSourceRead } from '@/lib/api/endpoints/run-volumes';
import { makeQueryClient } from '@/lib/query-client';
import { RunVolumeDialog } from '../components/run-volume-dialog';

const VOLUME_SOURCE = '/api/runs/{run_id}/volume-source';
const runId = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const METRICS = [
  metricFixture('broth_mass', 'Broth mass', { quantity_kind: 'vessel_mass' }),
  metricFixture('vessel_volume', 'Vessel volume', { quantity_kind: 'volume' }),
  metricFixture('broth_density', 'Broth density', { quantity_kind: 'density' }),
  metricFixture('evaporated_water', 'Evaporated water', {
    quantity_kind: 'cumulative_amount_removed',
  }),
];
const METRIC_PAGE = { metrics: METRICS, total: METRICS.length, limit: 200, offset: 0 };
const RECEIPT = {
  receipt_id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
  operation: 'run.volume_source.declare',
  idempotency_key: 'key',
  status_code: 200,
  committed_at: '2026-12-01T09:30:00Z',
  result: { kind: 'run' as const, id: runId, data_revision: '1' },
};
const CONTROLLER: DeclaredVolume = {
  source: 'controller',
  metric: { id: 'id-vessel_volume', code: 'vessel_volume', name: 'Vessel volume' },
  reading: null,
  broth_mass_tared: false,
  density: null,
  density_metric: null,
  gas_and_evaporation: null,
  evaporation: null,
  evaporation_metric: null,
  actor_name: 'Dana Scientist',
  declared_at: '2026-12-01T09:00:00Z',
};

const stored = (
  volume_source: DeclaredVolume | null = null,
  data_revision = '1'
): VolumeSourceRead => ({ run_id: runId, data_revision, volume_source });

function serve(declared: DeclaredVolume | null = null): ApiFetchStub {
  const api = stubApiFetch();
  api.on('get', VOLUME_SOURCE, stored(declared));
  api.on('get', '/api/metrics', METRIC_PAGE);
  api.on('put', VOLUME_SOURCE, RECEIPT);
  api.on('delete', VOLUME_SOURCE, RECEIPT);
  return api;
}

async function open(declared: DeclaredVolume | null, api = serve(declared)) {
  const onOpenChange = vi.fn();
  await render(<RunVolumeDialog runId={runId} open onOpenChange={onOpenChange} />);
  await screen.findByLabelText('Source');
  return { api, onOpenChange };
}

async function expectDeclared(api: ApiFetchStub, body: unknown, revision = '1') {
  await waitFor(() => expect(api.requestsTo('put', VOLUME_SOURCE)).toHaveLength(1));
  const sent = api.lastRequest('put', VOLUME_SOURCE);
  expect(sent.body).toEqual(body);
  expect(sent.headers.get('If-Match')).toBe(`"run:${runId}:${revision}"`);
  expect(sent.headers.get('Idempotency-Key')).toBeTruthy();
}

function expectRemovedOnce(api: ApiFetchStub) {
  const sent = api.requestsTo('delete', VOLUME_SOURCE);
  expect(sent.map(({ headers }) => headers.get('If-Match'))).toEqual([`"run:${runId}:1"`]);
  expect(sent[0].headers.get('Idempotency-Key')).toBeTruthy();
}

describe('RunVolumeDialog', () => {
  it('shows the saved volume and density options when their metrics are inactive', async () => {
    const user = userEvent.setup();
    await open({
      ...CONTROLLER,
      source: 'measured',
      reading: 'ungassed_volume',
      metric: { id: 'legacy-volume', code: 'legacy_volume', name: 'Legacy volume' },
      density: { form: 'series', metric_id: 'legacy-density' },
      density_metric: { id: 'legacy-density', code: 'legacy_density', name: 'Legacy density' },
    });

    for (const [field, label] of [
      ['Volume', 'Legacy volume · Inactive'],
      ['Density metric', 'Legacy density · Inactive'],
    ]) {
      const trigger = screen.getByLabelText(field);
      await waitFor(() => expect(trigger).toHaveTextContent(label));
      await user.click(trigger);
      expect(await screen.findByRole('option', { name: label })).toBeVisible();
      await user.keyboard('{Escape}');
    }
  });

  it('waits for the stored declaration on reopen and saves it at its read revision', async () => {
    const user = userEvent.setup();
    const onOpenChange = vi.fn();
    const dialog = (open: boolean) => (
      <RunVolumeDialog runId={runId} open={open} onOpenChange={onOpenChange} />
    );
    const api = serve();
    api.on('get', VOLUME_SOURCE, stored(null, '0'));
    const { rerender } = renderComponent(dialog(true), {
      wrapper: testQueryWrapper(makeQueryClient()),
    });

    expect(await screen.findByLabelText('Source')).toHaveTextContent('None');
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    rerender(dialog(false));

    const pendingRead = deferredReply<VolumeSourceRead>();
    api.on('get', VOLUME_SOURCE, pendingRead.promise);
    rerender(dialog(true));
    expect(await screen.findByText('Loading volume source…')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument();
    pendingRead.resolve(stored(CONTROLLER, '2'));

    expect(await screen.findByLabelText('Source')).toHaveTextContent('Controller volume');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    await expectDeclared(api, { source: 'controller', metric_id: 'id-vessel_volume' }, '2');
    expect(api.requestsTo('delete', VOLUME_SOURCE)).toHaveLength(0);
  });

  it('keeps a stale draft visible and disables saving again after a conflict', async () => {
    const user = userEvent.setup();
    const { api, onOpenChange } = await open(null);
    api.on('get', VOLUME_SOURCE, stored(CONTROLLER, '2'));
    api.on('delete', VOLUME_SOURCE, refusal(412, { code: 'precondition_failed' }));

    const save = screen.getByRole('button', { name: 'Save' });
    await user.click(save);

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The run changed. Reopen this dialog to review the current volume source.'
    );
    expect(await screen.findByLabelText('Source')).toHaveTextContent('None');
    expect(save).toBeDisabled();
    expectRemovedOnce(api);
    expect(onOpenChange).not.toHaveBeenCalled();
  });

  it('reports a failed volume source read and reads again on retry', async () => {
    const api = serve();
    api.on('get', VOLUME_SOURCE, inTurn(refusal(500, 'Volumes are offline.'), stored()));
    await render(<RunVolumeDialog runId={runId} open onOpenChange={vi.fn()} />);

    expect(await screen.findByRole('alert')).toHaveTextContent('Volumes are offline.');
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByLabelText('Source')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('reports a failed metric catalogue and reads it again on retry', async () => {
    const api = serve();
    api.on('get', '/api/metrics', inTurn(refusal(500, 'Metrics are offline.'), METRIC_PAGE));
    await open(null, api);

    expect(await screen.findByRole('alert')).toHaveTextContent('Metrics are offline.');
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));

    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    expect(api.requestsTo('get', '/api/metrics')).toHaveLength(2);
  });

  it('declares a tared broth mass with a constant density and an evaporation channel', async () => {
    const user = userEvent.setup();
    const { api, onOpenChange } = await open(null);

    await chooseOption(screen.getByLabelText('Source'), 'Broth mass over density', user);
    await chooseOption(screen.getByLabelText('Broth mass'), 'Broth mass', user);
    await user.click(screen.getByLabelText('Broth mass is tared'));
    await user.type(screen.getByLabelText('Density (g/L)'), '1070');
    await user.type(screen.getByLabelText('Density source'), 'Supplier sheet');
    await chooseOption(screen.getByLabelText('Evaporation'), 'Cumulative mass channel', user);
    await chooseOption(screen.getByLabelText('Evaporation metric'), 'Evaporated water', user);
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    await expectDeclared(api, {
      source: 'weight_over_density',
      metric_id: 'id-broth_mass',
      broth_mass_tared: true,
      density: { form: 'constant', g_per_l: 1070, source: 'Supplier sheet' },
      evaporation: { form: 'series', metric_id: 'id-evaporated_water' },
    });
  });

  it('declares a measured volume with a density channel and an evaporation rate', async () => {
    const user = userEvent.setup();
    const { api, onOpenChange } = await open(null);

    await chooseOption(screen.getByLabelText('Source'), 'Measured volume', user);
    await chooseOption(screen.getByLabelText('Volume'), 'Vessel volume', user);
    await chooseOption(screen.getByLabelText('Density'), 'Density channel', user);
    await chooseOption(screen.getByLabelText('Density metric'), 'Broth density', user);
    await chooseOption(screen.getByLabelText('Evaporation'), 'Constant rate', user);
    await user.type(screen.getByLabelText('Evaporation rate (g/h)'), '1.5');
    await user.type(screen.getByLabelText('Evaporation source'), 'Condensate trap');
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    await expectDeclared(api, {
      source: 'measured',
      metric_id: 'id-vessel_volume',
      reading: 'ungassed_volume',
      density: { form: 'series', metric_id: 'id-broth_density' },
      evaporation: { form: 'constant', g_per_h: 1.5, source: 'Condensate trap' },
    });
  });

  it('hides density and evaporation when switching to a controller source', async () => {
    const user = userEvent.setup();
    const { api, onOpenChange } = await open({
      ...CONTROLLER,
      source: 'measured',
      reading: 'ungassed_volume',
      density: { form: 'constant', g_per_l: 1070, source: 'Supplier sheet' },
      evaporation: { form: 'constant', g_per_h: 1.5, source: 'Condensate trap' },
    });

    await chooseOption(screen.getByLabelText('Source'), 'Controller volume', user);
    expect(screen.queryByLabelText('Density')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Evaporation')).not.toBeInTheDocument();
    await chooseOption(screen.getByLabelText('Volume'), 'Vessel volume', user);
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    await expectDeclared(api, { source: 'controller', metric_id: 'id-vessel_volume' });
  });

  it('offers only volume metrics for a measured volume and sends its reading', async () => {
    const user = userEvent.setup();
    const { api } = await open(null);

    await chooseOption(screen.getByLabelText('Source'), 'Measured volume', user);
    await user.click(screen.getByLabelText('Volume'));
    const options = await screen.findAllByRole('option');
    await user.click(screen.getByRole('option', { name: 'Vessel volume' }));
    await chooseOption(screen.getByLabelText('Reading'), 'Gassed level', user);
    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(options.map((option) => option.textContent)).toEqual(['Vessel volume']);
    await expectDeclared(api, {
      source: 'measured',
      metric_id: 'id-vessel_volume',
      reading: 'gassed_level',
    });
  });

  it('requires an accounting status and sends the declared evaporation rate', async () => {
    const user = userEvent.setup();
    const { api } = await open(null);

    await chooseOption(screen.getByLabelText('Source'), 'Reconstructed volume', user);
    await chooseOption(screen.getByLabelText('Volume'), 'Vessel volume', user);
    await user.click(screen.getByRole('button', { name: 'Save' }));
    expect(
      screen.getByText('Choose whether gas exchange and evaporation are counted.')
    ).toBeVisible();
    expect(api.requestsTo('put', VOLUME_SOURCE)).toHaveLength(0);

    await chooseOption(screen.getByLabelText('Gas exchange and evaporation'), 'Not counted', user);
    await chooseOption(screen.getByLabelText('Evaporation'), 'Constant rate', user);
    await user.type(screen.getByLabelText('Evaporation rate (g/h)'), '1.5');
    await user.type(screen.getByLabelText('Evaporation source'), 'Condensate trap');
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await expectDeclared(api, {
      source: 'reconstructed',
      metric_id: 'id-vessel_volume',
      gas_and_evaporation: 'not_counted',
      evaporation: { form: 'constant', g_per_h: 1.5, source: 'Condensate trap' },
    });
  });

  it('removes the declaration when the source is set to none', async () => {
    const user = userEvent.setup();
    const { api, onOpenChange } = await open(CONTROLLER);

    await chooseOption(screen.getByLabelText('Source'), 'None', user);
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    expectRemovedOnce(api);
    expect(api.requestsTo('put', VOLUME_SOURCE)).toHaveLength(0);
  });

  it('keeps the dialog open and shows the refusal when the server refuses', async () => {
    const user = userEvent.setup();
    const { api, onOpenChange } = await open(CONTROLLER);
    api.on(
      'put',
      VOLUME_SOURCE,
      refusal(422, {
        code: 'volume_source_invalid',
        message: 'The metric is not a volume.',
        field: 'metric_id',
      })
    );

    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(await screen.findByText('The metric is not a volume.')).toBeInTheDocument();
    expect(onOpenChange).not.toHaveBeenCalled();
  });

  it('refuses to send a density value without both times', async () => {
    const user = userEvent.setup();
    const { api } = await open(null);

    await chooseOption(screen.getByLabelText('Source'), 'Broth mass over density', user);
    await chooseOption(screen.getByLabelText('Broth mass'), 'Broth mass', user);
    await chooseOption(screen.getByLabelText('Density'), 'Measured value', user);
    await user.type(screen.getByLabelText('Density (g/L)'), '1050');
    await user.type(screen.getByLabelText('From (h)'), '0');
    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(screen.getByText('Enter both times.')).toBeInTheDocument();
    expect(api.requestsTo('put', VOLUME_SOURCE)).toHaveLength(0);
  });
});
