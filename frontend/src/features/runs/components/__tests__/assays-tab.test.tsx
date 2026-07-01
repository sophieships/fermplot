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

  it('reverses order when the active sort header is clicked again', async () => {
    render(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Glucose')).toBeInTheDocument());
    const timeHeader = screen.getByRole('button', { name: 'Sort by Time (h)' });
    // Already sorted by time asc by default; a second toggle flips to desc.
    await userEvent.click(timeHeader);

    const texts = dataRowTexts();
    expect(texts[0]).toContain('Glucose');
    expect(texts[1]).toContain('Lactate');
  });

  it('renders placeholders for join misses and text-only values', async () => {
    vi.mocked(samplesAPI.listRun).mockResolvedValue({
      samples: [],
      total: 0,
      limit: 500,
      offset: 0,
      has_more: false,
    } as never);
    vi.mocked(assayResultsAPI.listRun).mockResolvedValue({
      assay_results: [
        {
          id: 'r3',
          sample_id: 'missing',
          run_id: RUN_ID,
          measurement_type_id: 'm3',
          metric_code: 'obs',
          metric_display_name: 'Observation',
          value_numeric: null,
          value_text: 'clear',
          unit_symbol: null,
          quality: 'good',
          created_at: '2026-06-01T00:00:00Z',
          updated_at: '2026-06-01T00:00:00Z',
        },
      ],
      total: 1,
      limit: 500,
      offset: 0,
      has_more: false,
    } as never);

    render(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Observation')).toBeInTheDocument());
    const [row] = dataRowTexts();
    expect(row).toContain('clear');
  });

  it('shows an empty state when there are no assay results', async () => {
    vi.mocked(assayResultsAPI.listRun).mockResolvedValue({
      assay_results: [],
      total: 0,
      limit: 500,
      offset: 0,
      has_more: false,
    } as never);

    render(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    expect(await screen.findByText('No assay results recorded for this run.')).toBeInTheDocument();
  });

  it('reloads and notifies the parent after a new assay is saved', async () => {
    vi.mocked(metricsAPI.list).mockResolvedValue({
      total: 1,
      metrics: [
        {
          id: 'm1',
          code: 'glucose',
          display_name: 'Glucose',
          measurement_category: 'offline_assay',
          default_unit_id: null,
          is_timeseries: false,
          is_active: true,
          is_reviewed: true,
          updated_at: '2026-06-01T00:00:00Z',
        },
      ],
    } as never);
    vi.mocked(samplesAPI.create).mockResolvedValue({ id: 's-new' } as never);
    vi.mocked(assayResultsAPI.create).mockResolvedValue({ id: 'r-new' } as never);
    const onAssaysChanged = vi.fn();

    render(<AssaysTab runId={RUN_ID} onAssaysChanged={onAssaysChanged} />);

    await waitFor(() =>
      expect(screen.getByRole('option', { name: 'Glucose' })).toBeInTheDocument()
    );
    await userEvent.type(screen.getByLabelText('Sample code'), 'S-100');
    await userEvent.type(screen.getByLabelText('Sample time (h)'), '48');
    await userEvent.selectOptions(screen.getByLabelText('Analyte'), 'glucose');
    await userEvent.type(screen.getByLabelText('Value'), '3.3');
    await userEvent.type(screen.getByLabelText('Unit'), 'g/L');
    await userEvent.click(screen.getByRole('button', { name: 'Save assay result' }));

    await waitFor(() => expect(onAssaysChanged).toHaveBeenCalledTimes(1));
    // Initial load + reload after save.
    expect(vi.mocked(assayResultsAPI.listRun).mock.calls.length).toBeGreaterThanOrEqual(2);
  });
});
