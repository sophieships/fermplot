import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { toast } from '@/__tests__/toast-mock';
import { APIError } from '@/lib/api/errors';
import type { Metric } from '@/lib/validation/metrics.schema';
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

const glucose: Metric = {
  id: '6f0c2f0e-6a52-4c6e-9a3b-0d6a4a0f7c11',
  code: 'glucose',
  display_name: 'Glucose concentration',
  description: null,
  measurement_category: 'offline_assay',
  default_unit_id: null,
  quantity_kind: 'concentration',
  species: 'glucose',
  is_timeseries: true,
  alternative_names: [],
  sub_metrics: [],
  is_active: true,
  is_reviewed: true,
  validation_min: null,
  validation_max: null,
  created_at: '2026-10-01T00:00:00Z',
  updated_at: '2026-10-01T00:00:00Z',
};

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

  it('takes no species for a volume and sends none', async () => {
    renderForm({ ...glucose, code: 'vessel_volume', quantity_kind: 'volume', species: null });

    expect(screen.getByLabelText('Species')).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(mocks.update).toHaveBeenCalledWith(
      'vessel_volume',
      expect.objectContaining({ quantity_kind: 'volume', species: null })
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
