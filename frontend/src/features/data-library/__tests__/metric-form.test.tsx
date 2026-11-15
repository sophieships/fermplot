import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MetricForm } from '../components/metric-form';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import type { Metric } from '@/lib/validation/metrics.schema';

const mocks = vi.hoisted(() => ({ create: vi.fn(), update: vi.fn() }));
vi.mock('@/lib/api/endpoints/metrics', () => ({ metricsAPI: { create: mocks.create, update: mocks.update } }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>);
vi.mock('sonner', () => import('@/__tests__/toast-mock'));

const glucose: Metric = {
  id: '6f0c2f0e-6a52-4c6e-9a3b-0d6a4a0f7c11',
  code: 'glucose',
  display_name: 'Glucose concentration',
  description: null,
  measurement_category: 'offline_assay',
  default_unit_id: null,
  molar_mass: null,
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
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MetricForm open onOpenChange={vi.fn()} editingMetric={editingMetric} />
    </QueryClientProvider>
  );
}

describe('MetricForm', () => {
  beforeEach(() => {
    mocks.create.mockReset();
    mocks.update.mockReset().mockResolvedValue(glucose);
  });

  it('rejects a molar mass of 0 without sending the metric', async () => {
    renderForm();

    await userEvent.type(screen.getByLabelText('Display name'), 'Titer');
    await userEvent.type(screen.getByLabelText('Molar Mass (g/mol)'), '0');
    await userEvent.click(screen.getByRole('button', { name: 'Create metric' }));

    expect(screen.getByText('Molar mass must be greater than 0')).toBeInTheDocument();
    expect(mocks.create).not.toHaveBeenCalled();
  });

  it.each([
    ['', 'Species is required for this quantity kind'],
    [
      'Glucose',
      'Species must be a lower-case code of letters, digits and underscores, such as glucose',
    ],
  ])('rejects the species "%s" on an amount kind without sending the metric', async (species, message) => {
    renderForm(glucose);

    await userEvent.clear(screen.getByLabelText('Species'));
    if (species) await userEvent.type(screen.getByLabelText('Species'), species);
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(screen.getByText(message)).toBeInTheDocument();
    expect(mocks.update).not.toHaveBeenCalled();
  });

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
