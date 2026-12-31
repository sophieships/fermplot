import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { jsonResponse } from '@/__tests__/json-response';
import { testQueryWrapper } from '@/__tests__/query-client';
import { toast } from '@/__tests__/toast-mock';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { Metric } from '@/lib/api/endpoints/metrics';
import { MetricForm } from '../components/metric-form';

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

const glucose = metricFixture('glucose', 'Glucose concentration', {
  id: '6f0c2f0e-6a52-4c6e-9a3b-0d6a4a0f7c11',
  measurement_category: 'offline_assay',
  quantity_kind: 'concentration',
  species: 'glucose',
});

let api: ReturnType<typeof stubApiFetch>;

/** The body of the one update sent, once the form has sent it. */
async function sentUpdate(code = 'glucose') {
  await waitFor(() => expect(api.requestsTo('put', '/api/metrics/{code}')).toHaveLength(1));
  const { pathParams, body } = api.lastRequest('put', '/api/metrics/{code}');
  expect(pathParams).toEqual({ code });
  return body;
}

function renderForm(editingMetric?: Metric) {
  const onSuccess = vi.fn();
  const onOpenChange = vi.fn();
  function element(metric?: Metric, open = true) {
    return (
      <MetricForm
        open={open}
        onOpenChange={onOpenChange}
        editingMetric={metric}
        onSuccess={onSuccess}
      />
    );
  }
  const { rerender } = render(element(editingMetric), { wrapper: testQueryWrapper() });
  return {
    onSuccess,
    rerenderForm: (metric?: Metric, open = true) => rerender(element(metric, open)),
  };
}

describe('MetricForm', () => {
  beforeEach(() => {
    api = stubApiFetch();
    api.on('get', '/api/units', []);
    api.on('post', '/api/metrics', glucose);
    api.on('put', '/api/metrics/{code}', glucose);
  });

  it('offers the analysis roles and creates a metric with the selected role', async () => {
    renderForm();

    await userEvent.type(screen.getByLabelText('Display name'), 'Lactate concentration');
    const role = screen.getByRole('combobox', { name: 'Analysis role' });
    expect(role).toHaveTextContent('None');
    await userEvent.click(role);
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
      'None',
      'Biomass',
      'Product',
      'Substrate',
      'Peak',
    ]);
    await userEvent.click(screen.getByRole('option', { name: 'Product' }));
    await userEvent.click(screen.getByRole('button', { name: 'Create metric' }));

    await waitFor(() =>
      expect(api.lastRequest('post', '/api/metrics').body).toMatchObject({
        display_name: 'Lactate concentration',
        analysis_role: 'product',
      })
    );
  });

  it('clears the stored role when None is selected on edit', async () => {
    renderForm({ ...glucose, analysis_role: 'substrate' });

    const role = screen.getByRole('combobox', { name: 'Analysis role' });
    expect(role).toHaveTextContent('Substrate');
    await userEvent.click(role);
    await userEvent.click(screen.getByRole('option', { name: 'None' }));
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(await sentUpdate()).toMatchObject({ analysis_role: null });
  });

  it('preserves unrecognized classifications when editing another metric field', async () => {
    renderForm({
      ...glucose,
      measurement_category: 'sensor' as Metric['measurement_category'],
      quantity_kind: 'concentration_rate' as Metric['quantity_kind'],
    });

    expect(screen.getByText('Unknown category')).toBeInTheDocument();
    expect(screen.getByText('Unknown quantity kind')).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText('Display name'), ' (corrected)');
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    const sent = await sentUpdate();
    expect(sent).toMatchObject({ display_name: 'Glucose concentration (corrected)' });
    expect(sent).not.toHaveProperty('measurement_category');
    expect(sent).not.toHaveProperty('quantity_kind');
    expect(sent).not.toHaveProperty('species');
  });

  it.each([
    ['', 'Species is required for this quantity kind'],
    [
      'Glucose',
      'Species must be a lower-case code of letters, digits and underscores, such as glucose',
    ],
  ])(
    'rejects the species "%s" on an amount kind without sending the metric',
    async (species, message) => {
      renderForm(glucose);

      await userEvent.clear(screen.getByLabelText('Species'));
      if (species) await userEvent.type(screen.getByLabelText('Species'), species);
      await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

      expect(screen.getByText(message)).toBeInTheDocument();
      expect(api.requestsTo('put', '/api/metrics/{code}')).toHaveLength(0);
    }
  );

  it('sends the edited species with its quantity kind', async () => {
    renderForm(glucose);

    await userEvent.clear(screen.getByLabelText('Species'));
    await userEvent.type(screen.getByLabelText('Species'), 'fructose');
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(await sentUpdate()).toMatchObject({
      quantity_kind: 'concentration',
      species: 'fructose',
    });
  });

  it.each([
    ['a non-admin', 403, 'Forbidden', 'Only a platform administrator can change metrics.'],
    [
      'a duplicate code',
      409,
      "Metric with code 'titer' already exists",
      'A metric with this code already exists.',
    ],
    [
      'invalid limits',
      422,
      [
        {
          type: 'value_error',
          loc: ['body', 'validation_max'],
          msg: 'Value error, validation_max must be greater than validation_min',
        },
      ],
      'Value error, validation_max must be greater than validation_min',
    ],
  ])(
    'says why a create was refused for %s and keeps the draft',
    async (_case, status, detail, message) => {
      api.on('post', '/api/metrics', jsonResponse({ detail }, { status }));
      const { onSuccess } = renderForm();

      await userEvent.type(screen.getByLabelText('Display name'), 'Titer');
      await userEvent.click(screen.getByRole('button', { name: 'Create metric' }));

      await waitFor(() => {
        expect(toast.error).toHaveBeenCalledExactlyOnceWith(message);
        expect(screen.getByRole('button', { name: 'Create metric' })).toBeEnabled();
      });
      expect(onSuccess).not.toHaveBeenCalled();
      expect(screen.getByRole('dialog', { name: 'Create metric' })).toBeVisible();
      expect(screen.getByLabelText('Display name')).toHaveValue('Titer');
    }
  );

  it('shows the shared busy message for a 409 command_busy, not the duplicate-code message', async () => {
    api.on('put', '/api/metrics/{code}', refusal(409, { code: 'command_busy' }));
    renderForm(glucose);

    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        'Another command is still running. Try again in a moment.'
      )
    );
  });

  it.each([
    ['vessel_volume', 'volume'],
    ['airflow_lpm', 'inlet_gas_flow'],
    ['base_bottle_mass', 'bottle_mass'],
  ] as const)('takes no species for %s, a %s, and sends none', async (code, kind) => {
    renderForm({ ...glucose, code, quantity_kind: kind, species: null });

    expect(screen.getByLabelText('Species')).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(await sentUpdate(code)).toMatchObject({ quantity_kind: kind, species: null });
  });

  it('requires a species for an outlet gas fraction', async () => {
    renderForm({
      ...glucose,
      code: 'o2_percent',
      quantity_kind: 'outlet_gas_fraction',
      species: 'oxygen',
    });

    await userEvent.clear(screen.getByLabelText('Species'));
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(screen.getByText('Species is required for this quantity kind')).toBeInTheDocument();
    expect(api.requestsTo('put', '/api/metrics/{code}')).toHaveLength(0);
  });

  it('shows Analyzer sample flow for the stored sample-flow kind', () => {
    renderForm({ ...glucose, quantity_kind: 'analyser_sample_flow', species: null });

    expect(screen.getByRole('combobox', { name: 'Quantity kind' })).toHaveTextContent(
      'Analyzer sample flow'
    );
  });

  it('shows bottle mass and submits it without a species', async () => {
    renderForm({
      ...glucose,
      code: 'base_bottle_mass',
      quantity_kind: 'bottle_mass',
      species: null,
    });

    expect(screen.getByRole('combobox', { name: 'Quantity kind' })).toHaveTextContent(
      'Bottle mass'
    );
    expect(screen.getByLabelText('Species')).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(await sentUpdate('base_bottle_mass')).toMatchObject({
      quantity_kind: 'bottle_mass',
      species: null,
    });
  });

  it('keeps the draft for the current record and resets it for a different record or reopening', async () => {
    const { rerenderForm } = renderForm(glucose);
    await userEvent.clear(screen.getByLabelText('Display name'));
    await userEvent.type(screen.getByLabelText('Display name'), 'Glucose draft');

    rerenderForm({ ...glucose, display_name: 'Glucose from the catalog' });
    expect(screen.getByLabelText('Display name')).toHaveValue('Glucose draft');

    const volume = { ...glucose, code: 'vessel_volume', display_name: 'Vessel volume' };
    rerenderForm(volume);
    expect(screen.getByLabelText('Display name')).toHaveValue('Vessel volume');

    await userEvent.clear(screen.getByLabelText('Display name'));
    rerenderForm(volume, false);
    rerenderForm(volume);
    expect(screen.getByLabelText('Display name')).toHaveValue('Vessel volume');
  });
});
