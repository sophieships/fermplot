import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { AssaysTab } from '../assays-tab';

vi.mock('@/lib/api/endpoints/metrics', () => ({
  metricsAPI: { list: vi.fn() },
}));

vi.mock('@/lib/api/endpoints/samples', () => ({
  samplesAPI: { listAllRun: vi.fn(), create: vi.fn() },
  assayResultsAPI: { listAllRun: vi.fn(), create: vi.fn() },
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

/**
 * A cell that comes off below `md`. Read through `classList` rather than matched
 * in the merged class string, which would pin the order the two classes happen to
 * be written in.
 */
function isSecondaryColumn(cell: Element): boolean {
  return cell.classList.contains('hidden') && cell.classList.contains('md:table-cell');
}

function dataRowTexts(): string[] {
  return screen
    .getAllByRole('row')
    .slice(1)
    .map((row) => row.textContent ?? '');
}

// The analyte picker is the design-system Select now, which needs these under jsdom and
// only renders its options while it is open.
beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});

async function chooseAnalyte(name: string): Promise<void> {
  await userEvent.click(screen.getByLabelText('Analyte'));
  await userEvent.click(await screen.findByRole('option', { name }));
}

describe('AssaysTab', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(metricsAPI.list).mockResolvedValue({ metrics: [], total: 0 } as never);
    vi.mocked(samplesAPI.listAllRun).mockResolvedValue({
      items: samples,
      total: 2,
      truncated: false,
    } as never);
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: results,
      total: 2,
      truncated: false,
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
    vi.mocked(samplesAPI.listAllRun).mockResolvedValue({
      items: [],
      total: 0,
      truncated: false,
    } as never);
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [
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
      truncated: false,
    } as never);

    render(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Observation')).toBeInTheDocument());
    const [row] = dataRowTexts();
    expect(row).toContain('clear');
  });

  // "good ✓ / suspect ! / bad ✕ -- always glyph + label": the cell used to print
  // the wire enum, which is neither a word nor readable without colour.
  it('renders each quality flag as a glyph and a label, never the raw enum', async () => {
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: (['good', 'suspect', 'bad'] as const).map((quality, index) => ({
        id: `q${index}`,
        sample_id: 's1',
        run_id: RUN_ID,
        measurement_type_id: `m${index}`,
        metric_code: `metric-${quality}`,
        metric_display_name: `Metric ${index}`,
        value_numeric: index,
        unit_symbol: 'g/L',
        quality,
        created_at: '2026-06-01T00:00:00Z',
        updated_at: '2026-06-01T00:00:00Z',
      })),
      total: 3,
      truncated: false,
    } as never);

    render(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Metric 0')).toBeInTheDocument());

    const qualityCells = screen
      .getAllByRole('row')
      .slice(1)
      .map((row) => Array.from(row.querySelectorAll('td'))[7]);
    expect(qualityCells.map((cell) => cell.textContent)).toEqual(['✓Good', '!Suspect', '✕Bad']);
    // The glyph is decoration; the label is what a screen reader reads out.
    for (const cell of qualityCells) {
      expect(cell.querySelector('[aria-hidden="true"]')).not.toBeNull();
    }
    expect(screen.queryByText('suspect')).not.toBeInTheDocument();
  });

  // #478: nine columns need roughly 900px, so below `md` the three read last come
  // off. Head and cells have to go together -- hiding a head alone shifts every
  // row one column left.
  it('drops the secondary columns below md, head and cells together', async () => {
    render(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Glucose')).toBeInTheDocument());

    const rows = screen.getAllByRole('row');
    const headers = Array.from(rows[0].querySelectorAll('th'));
    const hiddenHeaders = headers.filter(isSecondaryColumn);
    expect(hiddenHeaders.map((cell) => cell.textContent)).toEqual([
      'Method',
      'Dilution',
      'Created',
    ]);
    // Nine on a desktop; the six that stay below `md` are Sample, Time, Analyte,
    // Value, Unit and Quality.
    expect(headers).toHaveLength(9);

    // Method, Dilution and Created sit at 5, 6 and 8; Quality at 7 stays.
    for (const row of rows.slice(1)) {
      const cells = Array.from(row.querySelectorAll('td'));
      const hiddenCells = cells
        .map((cell, index) => (isSecondaryColumn(cell) ? index : -1))
        .filter((index) => index >= 0);
      expect(hiddenCells).toEqual([5, 6, 8]);
    }
  });

  // Only the inner Previous/Page/Next group: the row around it is already
  // `flex-col` until `sm`, so it cannot overflow a phone by construction.
  it('keeps the pagination controls on as many lines as they need', async () => {
    render(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Glucose')).toBeInTheDocument());

    const previous = screen.getByRole('button', { name: 'Previous' });
    expect(previous.parentElement).toHaveClass('flex-wrap');
  });

  it('shows an empty state when there are no assay results', async () => {
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [],
      total: 0,
      truncated: false,
    } as never);

    render(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    expect(await screen.findByText('No assay results recorded for this run.')).toBeInTheDocument();
  });

  it('withholds manual entry until samples for the current run are loaded', async () => {
    let resolveSamples: (value: unknown) => void = () => undefined;
    let resolveResults: (value: unknown) => void = () => undefined;
    vi.mocked(samplesAPI.listAllRun).mockReturnValueOnce(
      new Promise((resolve) => {
        resolveSamples = resolve;
      }) as never
    );
    vi.mocked(assayResultsAPI.listAllRun).mockReturnValueOnce(
      new Promise((resolve) => {
        resolveResults = resolve;
      }) as never
    );

    render(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    expect(screen.queryByRole('button', { name: 'Save assay result' })).not.toBeInTheDocument();

    await act(async () => {
      resolveSamples({ items: samples, total: 2, truncated: false });
      resolveResults({ items: results, total: 2, truncated: false });
    });

    expect(await screen.findByRole('button', { name: 'Save assay result' })).toBeInTheDocument();
  });

  it('pages the rendered table at 100 rows and resets after sorting', async () => {
    const manyResults = Array.from({ length: 101 }, (_, index) => ({
      ...results[0],
      id: `result-${index}`,
      metric_display_name: `Analyte ${index.toString().padStart(3, '0')}`,
    }));
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: manyResults,
      total: 101,
      truncated: false,
    } as never);

    render(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Analyte 000')).toBeInTheDocument());
    expect(screen.getAllByRole('row')).toHaveLength(101);
    expect(screen.queryByText('Analyte 100')).not.toBeInTheDocument();
    expect(screen.getByText('Showing 1–100 of 101 loaded results (101 total)')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(screen.getByText('Analyte 100')).toBeInTheDocument();
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Sort by Analyte' }));
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument();
    expect(screen.queryByText('Analyte 100')).not.toBeInTheDocument();
  });

  it('shows loaded and total counts when bounded data is incomplete', async () => {
    vi.mocked(samplesAPI.listAllRun).mockResolvedValue({
      items: samples,
      total: 5200,
      truncated: true,
    } as never);
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: results,
      total: 5100,
      truncated: true,
    } as never);

    render(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    expect(await screen.findByText(/Assay data is incomplete/)).toHaveTextContent(
      'Loaded 2 of 5100 results. Loaded 2 of 5200 samples.'
    );
  });

  it('ignores a superseded load after the run changes', async () => {
    let resolveOldSamples: (value: unknown) => void = () => undefined;
    let resolveOldResults: (value: unknown) => void = () => undefined;
    const oldSamples = new Promise((resolve) => {
      resolveOldSamples = resolve;
    });
    const oldResults = new Promise((resolve) => {
      resolveOldResults = resolve;
    });
    vi.mocked(samplesAPI.listAllRun)
      .mockReturnValueOnce(oldSamples as never)
      .mockResolvedValueOnce({ items: samples, total: 2, truncated: false } as never);
    vi.mocked(assayResultsAPI.listAllRun)
      .mockReturnValueOnce(oldResults as never)
      .mockResolvedValueOnce({ items: results, total: 2, truncated: false } as never);
    const { rerender } = render(<AssaysTab runId="old-run" onAssaysChanged={vi.fn()} />);

    rerender(<AssaysTab runId="new-run" onAssaysChanged={vi.fn()} />);
    await waitFor(() => expect(screen.getByText('Glucose')).toBeInTheDocument());

    await act(async () => {
      resolveOldSamples({
        items: [{ ...samples[0], sample_code: 'STALE-SAMPLE' }],
        total: 1,
        truncated: false,
      });
      resolveOldResults({
        items: [{ ...results[0], metric_display_name: 'Stale analyte' }],
        total: 1,
        truncated: false,
      });
      await Promise.all([oldSamples, oldResults]);
    });

    expect(screen.queryByText('Stale analyte')).not.toBeInTheDocument();
    expect(screen.getByText('Glucose')).toBeInTheDocument();
  });

  it('reuses a later-page sample for manual entry instead of creating a duplicate', async () => {
    const laterSample = { ...samples[1], id: 's501', sample_code: 'S-501' };
    const laterResult = {
      ...results[0],
      id: 'r501',
      sample_id: laterSample.id,
      metric_display_name: 'Later-page glucose',
    };
    vi.mocked(samplesAPI.listAllRun).mockResolvedValue({
      items: [...samples, laterSample],
      total: 501,
      truncated: false,
    } as never);
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [...results, laterResult],
      total: 501,
      truncated: false,
    } as never);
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
    vi.mocked(assayResultsAPI.create).mockResolvedValue({ id: 'new-result' } as never);

    render(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    expect(await screen.findByText('Later-page glucose')).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText('Sample code'), 'S-501');
    await userEvent.type(screen.getByLabelText('Sample time (h)'), '24');
    await chooseAnalyte('Glucose');
    await userEvent.type(screen.getByLabelText('Value'), '3.3');
    await userEvent.type(screen.getByLabelText('Unit'), 'g/L');
    await userEvent.click(screen.getByRole('button', { name: 'Save assay result' }));

    await waitFor(() => expect(assayResultsAPI.create).toHaveBeenCalled());
    expect(samplesAPI.create).not.toHaveBeenCalled();
    expect(assayResultsAPI.create).toHaveBeenCalledWith('s501', expect.any(Object));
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
    vi.mocked(assayResultsAPI.create).mockResolvedValue({
      id: 'r-new',
      data_revision: '11',
    } as never);
    const onAssaysChanged = vi.fn();

    render(<AssaysTab runId={RUN_ID} onAssaysChanged={onAssaysChanged} />);

    // Manual entry is withheld until this run's samples have loaded.
    await userEvent.type(await screen.findByLabelText('Sample code'), 'S-100');
    await userEvent.type(screen.getByLabelText('Sample time (h)'), '48');
    await chooseAnalyte('Glucose');
    await userEvent.type(screen.getByLabelText('Value'), '3.3');
    await userEvent.type(screen.getByLabelText('Unit'), 'g/L');
    await userEvent.click(screen.getByRole('button', { name: 'Save assay result' }));

    await waitFor(() => expect(onAssaysChanged).toHaveBeenCalledWith('11'));
    // Initial load + reload after save.
    expect(vi.mocked(assayResultsAPI.listAllRun).mock.calls.length).toBeGreaterThanOrEqual(2);
  });
});
