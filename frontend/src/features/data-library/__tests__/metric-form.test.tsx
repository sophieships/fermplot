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
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MetricForm open onOpenChange={vi.fn()} editingMetric={editingMetric} onSuccess={onSuccess} />
    </QueryClientProvider>
  );
  return onSuccess;
}

describe('MetricForm', () => {
  beforeEach(() => {
    mocks.create.mockReset();
    mocks.update.mockReset().mockResolvedValue(glucose);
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
    const onSuccess = renderForm();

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
});
