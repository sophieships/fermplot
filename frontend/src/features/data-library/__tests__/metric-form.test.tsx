import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { toast } from '@/__tests__/toast-mock';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { Metric } from '@/lib/api/endpoints/metrics';
import { APIError } from '@/lib/api/errors';
import { MetricForm } from '../components/metric-form';

const mocks = vi.hoisted(() => ({ create: vi.fn(), update: vi.fn() }));
vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({ metricsAPI: { create: mocks.create, update: mocks.update } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/metrics')
    >
);
vi.mock('sonner', () => import('@/__tests__/toast-mock'));

const glucose = metricFixture('glucose', 'Glucose concentration', {
  id: '6f0c2f0e-6a52-4c6e-9a3b-0d6a4a0f7c11',
  measurement_category: 'offline_assay',
  quantity_kind: 'concentration',
  species: 'glucose',
});

function renderForm(editingMetric?: Metric) {
  const onSuccess = vi.fn();
  const onOpenChange = vi.fn();
  const client = new QueryClient();
  function element(metric?: Metric, open = true) {
    return (
      <QueryClientProvider client={client}>
        <MetricForm
          open={open}
          onOpenChange={onOpenChange}
          editingMetric={metric}
          onSuccess={onSuccess}
        />
      </QueryClientProvider>
    );
  }
  const { rerender } = render(element(editingMetric));
  return {
    onSuccess,
    rerenderForm: (metric?: Metric, open = true) => rerender(element(metric, open)),
  };
}

describe('MetricForm', () => {
  beforeEach(() => {
    mocks.create.mockReset();
    mocks.update.mockReset().mockResolvedValue(glucose);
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

    expect(mocks.create).toHaveBeenCalledWith(
      expect.objectContaining({ display_name: 'Lactate concentration', analysis_role: 'product' })
    );
  });

  it('clears the stored role when None is selected on edit', async () => {
    renderForm({ ...glucose, analysis_role: 'substrate' });

    const role = screen.getByRole('combobox', { name: 'Analysis role' });
    expect(role).toHaveTextContent('Substrate');
    await userEvent.click(role);
    await userEvent.click(screen.getByRole('option', { name: 'None' }));
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(mocks.update).toHaveBeenCalledWith(
      'glucose',
      expect.objectContaining({ analysis_role: null })
    );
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

    expect(mocks.update.mock.lastCall?.[1]).toMatchObject({
      display_name: 'Glucose concentration (corrected)',
    });
    expect(mocks.update.mock.lastCall?.[1]).not.toHaveProperty('measurement_category');
    expect(mocks.update.mock.lastCall?.[1]).not.toHaveProperty('quantity_kind');
    expect(mocks.update.mock.lastCall?.[1]).not.toHaveProperty('species');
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
      expect(mocks.update).not.toHaveBeenCalled();
    }
  );

  it('sends the edited species with its quantity kind', async () => {
    renderForm(glucose);

    await userEvent.clear(screen.getByLabelText('Species'));
    await userEvent.type(screen.getByLabelText('Species'), 'fructose');
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(mocks.update).toHaveBeenCalledWith(
      'glucose',
      expect.objectContaining({ quantity_kind: 'concentration', species: 'fructose' })
    );
  });

  it('shows the failure toast and keeps the metric draft after a refused save', async () => {
    mocks.create.mockRejectedValueOnce(new APIError(403, 'Forbidden'));
    const { onSuccess } = renderForm();

    await userEvent.type(screen.getByLabelText('Display name'), 'Titer');
    await userEvent.click(screen.getByRole('button', { name: 'Create metric' }));

    await waitFor(() => {
      expect(toast.error).toHaveBeenCalledExactlyOnceWith(
        'Only a platform administrator can change metrics.'
      );
      expect(screen.getByRole('button', { name: 'Create metric' })).toBeEnabled();
    });
    expect(onSuccess).not.toHaveBeenCalled();
    expect(screen.getByRole('dialog', { name: 'Create metric' })).toBeVisible();
    expect(screen.getByLabelText('Display name')).toHaveValue('Titer');
  });

  it.each([
    ['vessel_volume', 'volume'],
    ['airflow_lpm', 'inlet_gas_flow'],
    ['base_bottle_mass', 'bottle_mass'],
  ] as const)('takes no species for %s, a %s, and sends none', async (code, kind) => {
    renderForm({ ...glucose, code, quantity_kind: kind, species: null });

    expect(screen.getByLabelText('Species')).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(mocks.update).toHaveBeenCalledWith(
      code,
      expect.objectContaining({ quantity_kind: kind, species: null })
    );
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
    expect(mocks.update).not.toHaveBeenCalled();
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

    expect(mocks.update).toHaveBeenCalledWith(
      'base_bottle_mass',
      expect.objectContaining({ quantity_kind: 'bottle_mass', species: null })
    );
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
    expect(mocks.update).not.toHaveBeenCalled();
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
