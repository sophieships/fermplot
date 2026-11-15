import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { MetricDetailPanel } from '../components/metric-detail-panel';

const metric = {
  code: 'glucose_delivered',
  display_name: 'Glucose delivered',
  is_active: true,
  is_reviewed: true,
  measurement_category: 'process_variable',
  description: null,
  is_timeseries: true,
  molar_mass: null,
  quantity_kind: 'cumulative_amount_delivered',
  species: 'glucose',
  validation_min: null,
  validation_max: null,
  alternative_names: [],
  sub_metrics: [],
  created_at: '2026-10-01T00:00:00Z',
  updated_at: '2026-10-01T00:00:00Z',
};

vi.mock('../hooks/use-metric-detail', () => ({
  useMetricDetail: () => ({ data: metric, isLoading: false, error: null }),
}));

describe('MetricDetailPanel', () => {
  it('shows what the metric is a quantity of and of what kind', () => {
    render(<MetricDetailPanel metricCode={metric.code} onEdit={vi.fn()} onDelete={vi.fn()} />);

    expect(screen.getByText('Quantity kind').nextElementSibling).toHaveTextContent(
      'Cumulative amount delivered'
    );
    expect(screen.getByText('Species').nextElementSibling).toHaveTextContent('glucose');
  });
});
