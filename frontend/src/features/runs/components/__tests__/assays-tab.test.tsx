import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AssaysTab } from '../assays-tab';

vi.mock('@/lib/api/endpoints/metrics', () => ({
  metricsAPI: { list: vi.fn() },
}));

vi.mock('@/lib/api/endpoints/samples', () => ({
  samplesAPI: { listRun: vi.fn(), create: vi.fn() },
  assayResultsAPI: { listRun: vi.fn(), create: vi.fn() },
}));

import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { assayResultsAPI, samplesAPI } from '@/lib/api/endpoints/samples';

const RUN_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';

const samples = [
  {
    id: 's1',
    run_id: RUN_ID,
    sample_code: 'S-001',
    sample_time_hours: 2,
    time_source: 'manual',
    created_at: '2026-06-01T00:00:00Z',
    updated_at: '2026-06-01T00:00:00Z',
  },
  {
    id: 's2',
    run_id: RUN_ID,
    sample_code: 'S-002',
    sample_time_hours: 24,
    time_source: 'manual',
    created_at: '2026-06-01T00:00:00Z',
    updated_at: '2026-06-01T00:00:00Z',
  },
];

const results = [
  {
    id: 'r1',
    sample_id: 's2',
    run_id: RUN_ID,
    measurement_type_id: 'm1',
    metric_code: 'glucose',
    metric_display_name: 'Glucose',
    value_numeric: 4.2,
    unit_symbol: 'g/L',
    quality: 'good',
    created_at: '2026-06-01T00:00:00Z',
    updated_at: '2026-06-01T00:00:00Z',
  },
  {
    id: 'r2',
    sample_id: 's1',
    run_id: RUN_ID,
    measurement_type_id: 'm2',
    metric_code: 'lactate',
    metric_display_name: 'Lactate',
    value_numeric: 1.1,
    unit_symbol: 'g/L',
    quality: 'good',
    created_at: '2026-06-01T00:00:00Z',
    updated_at: '2026-06-01T00:00:00Z',
  },
];

function dataRowTexts(): string[] {
  return screen
    .getAllByRole('row')
    .slice(1)
    .map((row) => row.textContent ?? '');
}

describe('AssaysTab', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(metricsAPI.list).mockResolvedValue({ metrics: [], total: 0 } as never);
    vi.mocked(samplesAPI.listRun).mockResolvedValue({
      samples,
      total: 2,
      limit: 100,
      offset: 0,
      has_more: false,
    } as never);
    vi.mocked(assayResultsAPI.listRun).mockResolvedValue({
      assay_results: results,
      total: 2,
      limit: 100,
      offset: 0,
      has_more: false,
    } as never);
  });

  it('lists assay results joined with sample time, including non-overlapping analytes', async () => {
    render(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Glucose')).toBeInTheDocument());
    // Lactate has no continuous counterpart but is still listed in the table.
    expect(screen.getByText('Lactate')).toBeInTheDocument();

    // Default sort is by time ascending: S-001 (2h, Lactate) before S-002 (24h, Glucose).
    const texts = dataRowTexts();
    expect(texts[0]).toContain('Lactate');
    expect(texts[1]).toContain('Glucose');
  });

  it('re-sorts rows when a sortable header is clicked', async () => {
    render(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Glucose')).toBeInTheDocument());
    await userEvent.click(screen.getByRole('button', { name: 'Sort by Analyte' }));

    const texts = dataRowTexts();
    expect(texts[0]).toContain('Glucose');
    expect(texts[1]).toContain('Lactate');
  });
});
