import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MetricDetailPanel } from '../components/metric-detail-panel';

const metric = {
  code: 'glucose_delivered',
  display_name: 'Glucose delivered',
  is_active: true,
  is_reviewed: true,
  measurement_category: 'process_variable',
  description: null,
  is_timeseries: true,
  quantity_kind: 'cumulative_amount_delivered',
  species: 'glucose',
  validation_min: null,
  validation_max: null,
  alternative_names: [],
  sub_metrics: [],
  created_at: '2026-10-01T00:00:00Z',
  updated_at: '2026-10-01T00:00:00Z',
};

const detail = vi.hoisted(() => ({ error: null as Error | null, refetch: vi.fn() }));

vi.mock('../hooks/use-metric-detail', () => ({
  useMetricDetail: () => ({
    data: detail.error ? undefined : metric,
    isLoading: false,
    error: detail.error,
    refetch: detail.refetch,
  }),
}));

afterEach(() => {
  detail.error = null;
  detail.refetch.mockReset();
});

describe('MetricDetailPanel', () => {
  it('shows what the metric is a quantity of and of what kind', () => {
    render(<MetricDetailPanel metricCode={metric.code} onEdit={vi.fn()} onDelete={vi.fn()} />);

    expect(screen.getByText('Quantity kind').nextElementSibling).toHaveTextContent(
      'Cumulative amount delivered'
    );
    expect(screen.getByText('Species').nextElementSibling).toHaveTextContent('glucose');
  });

  it('shows why the metric failed to load and reads it again on retry', () => {
    detail.error = new Error('Metric service unavailable');
    render(<MetricDetailPanel metricCode={metric.code} onEdit={vi.fn()} onDelete={vi.fn()} />);

    expect(screen.getByText('Metric service unavailable')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(detail.refetch).toHaveBeenCalled();
  });
});
