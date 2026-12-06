import { type QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement, ReactNode } from 'react';
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { makeAssay, makeSample } from '@/__tests__/fixtures/run';
import { createTestQueryClient } from '@/__tests__/query-client';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { AssaysTab } from '../assays-tab';

const session = vi.hoisted(() => ({ role: 'technician' }));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: session.role } },
  }),
}));

const GRAMS_PER_LITRE_ID = 'cccccccc-cccc-cccc-cccc-cccccccccccc';

vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({
      metricsAPI: { list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>
);

vi.mock(
  '@/lib/api/endpoints/units',
  () =>
    ({
      unitsAPI: {
        list: vi.fn(async () => [
          unitFixture({
            id: GRAMS_PER_LITRE_ID,
            symbol: 'g/L',
            name: 'Grams per litre',
            unit_type: 'concentration',
            base_unit_id: null,
          }),
        ]),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/units')>
);

vi.mock(
  '@/lib/api/endpoints/samples',
  () =>
    ({
      samplesAPI: { listAllRun: vi.fn(), create: vi.fn() },
      assayResultsAPI: { listAllRun: vi.fn(), create: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/samples')>
);

import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { commandReceipt } from '@/__tests__/command-receipt';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { type AssayResultRead, assayResultsAPI, samplesAPI } from '@/lib/api/endpoints/samples';

const RUN_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';

const samples = [
  makeSample({ id: 's1', run_id: RUN_ID, sample_time_hours: 2 }),
  makeSample({ id: 's2', run_id: RUN_ID, sample_code: 'S-002', sample_time_hours: 24 }),
];

function resultFixture(overrides: Partial<ReturnType<typeof makeAssay>>) {
  return makeAssay({
    acquisition_id: null,
    observation_origin: null,
    descriptor: null,
    canonical_status: 'canonical_unit_missing',
    canonical_value_numeric: null,
    value_numeric: null,
    unit_symbol: 'g/L',
    run_id: RUN_ID,
    ...overrides,
  });
}

const results = [
  resultFixture({
    id: 'r1',
    sample_id: 's2',
    measurement_type_id: 'm1',
    metric_code: 'glucose',
    metric_display_name: 'Glucose',
    value_numeric: 4.2,
  }),
  resultFixture({
    id: 'r2',
    sample_id: 's1',
    measurement_type_id: 'm2',
    metric_code: 'lactate',
    metric_display_name: 'Lactate',
    value_numeric: 1.1,
  }),
];

function renderTab(ui: ReactElement, client: QueryClient = createTestQueryClient()) {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return render(ui, { wrapper });
}

function isSecondaryColumn(cell: Element): boolean {
  return cell.classList.contains('hidden') && cell.classList.contains('md:table-cell');
}

function assayTable() {
  return within(screen.getByRole('table', { name: 'Assay results' }));
}

function dataRowTexts(): string[] {
  return assayTable()
    .getAllByRole('row')
    .slice(1)
    .map((row) => row.textContent ?? '');
}

// formatTimestamp keeps each formatter in the zone it was built in, so the reader's zone is set
// before the first render of the file.
const hostZone = process.env.TZ;
beforeAll(() => {
  process.env.TZ = 'America/New_York';
});
afterAll(() => {
  if (hostZone === undefined) delete process.env.TZ;
  else process.env.TZ = hostZone;
});

// The design-system Select needs these under jsdom and only renders its options while open.
beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});

async function openEntryForm(): Promise<void> {
  await userEvent.click(await screen.findByRole('button', { name: 'Add assay result' }));
}

async function chooseAnalyte(name: string): Promise<void> {
  await userEvent.click(screen.getByLabelText('Analyte'));
  await userEvent.click(await screen.findByRole('option', { name: new RegExp(`^${name}`) }));
}

describe('AssaysTab', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    session.role = 'technician';
    vi.mocked(metricsAPI.list).mockResolvedValue({ metrics: [], total: 0 });
    vi.mocked(samplesAPI.listAllRun).mockResolvedValue({
      items: samples,
      total: 2,
      truncated: false,
    });
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: results,
      total: 2,
      truncated: false,
    });
  });

  it('lists assay results joined with sample time, including non-overlapping analytes', async () => {
    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Glucose')).toBeInTheDocument());
    expect(screen.getByText('Lactate')).toBeInTheDocument();

    const texts = dataRowTexts();
    expect(texts[0]).toContain('Lactate');
    expect(texts[1]).toContain('Glucose');
  });

  it("shows when a result was created on the reader's clock", async () => {
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [{ ...results[0], created_at: '2025-02-19T20:00:00Z' }],
      total: 1,
      truncated: false,
    });

    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    expect(await screen.findByText('19 Feb 2025, 15:00 GMT-5')).toBeInTheDocument();
  });

  it('shows neutral placeholders for unfamiliar assay flags', async () => {
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [
        {
          ...results[0],
          quality: 'provisional' as AssayResultRead['quality'],
          censoring: 'interval' as AssayResultRead['censoring'],
        },
      ],
      total: 1,
      truncated: false,
    });
    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    const row = await screen.findByRole('row', { name: /Glucose/ });
    expect(within(row).getByText('Unknown quality')).toBeInTheDocument();
    expect(within(row).getAllByRole('cell')[3]).toHaveTextContent(/^--$/);
  });

  it('re-sorts rows when a sortable header is clicked', async () => {
    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Glucose')).toBeInTheDocument());
    await userEvent.click(screen.getByRole('button', { name: 'Sort by Analyte' }));

    const texts = dataRowTexts();
    expect(texts[0]).toContain('Glucose');
    expect(texts[1]).toContain('Lactate');
  });

  it('reverses order when the active sort header is clicked again', async () => {
    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Glucose')).toBeInTheDocument());
    const timeHeader = screen.getByRole('button', { name: 'Sort by Time (h)' });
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
    });
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [
        resultFixture({
          id: 'r3',
          sample_id: 'missing',
          measurement_type_id: 'm3',
          metric_code: 'obs',
          metric_display_name: 'Observation',
          value_numeric: null,
          value_text: 'clear',
          unit_symbol: null,
        }),
      ],
      total: 1,
      truncated: false,
    });

    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Observation')).toBeInTheDocument());
    const [row] = dataRowTexts();
    expect(row).toContain('clear');
  });

  it('renders each quality flag as a glyph and a label, never the raw enum', async () => {
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: (['good', 'suspect', 'bad'] as const).map((quality, index) =>
        resultFixture({
          id: `q${index}`,
          sample_id: 's1',
          measurement_type_id: `m${index}`,
          metric_code: `metric-${quality}`,
          metric_display_name: `Metric ${index}`,
          value_numeric: index,
          quality,
        })
      ),
      total: 3,
      truncated: false,
    });

    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Metric 0')).toBeInTheDocument());

    const qualityCells = assayTable()
      .getAllByRole('row')
      .slice(1)
      .map((row) => Array.from(row.querySelectorAll('td'))[7]);
    expect(qualityCells.map((cell) => cell.textContent)).toEqual(['✓Good', '!Suspect', '✕Bad']);
    for (const cell of qualityCells) {
      expect(cell.querySelector('[aria-hidden="true"]')).not.toBeNull();
    }
    expect(screen.queryByText('suspect')).not.toBeInTheDocument();
  });

  it('drops the secondary columns below md, head and cells together', async () => {
    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Glucose')).toBeInTheDocument());

    const rows = assayTable().getAllByRole('row');
    const headers = Array.from(rows[0].querySelectorAll('th'));
    const hiddenHeaders = headers.filter(isSecondaryColumn);
    // No result here was converted, so the Reported column is not among them.
    expect(hiddenHeaders.map((cell) => cell.textContent)).toEqual([
      'Method',
      'Dilution',
      'Created',
    ]);
    expect(headers.at(-1)).toHaveTextContent('Actions');

    for (const row of rows.slice(1)) {
      const cells = Array.from(row.querySelectorAll('td'));
      const hiddenCells = cells
        .map((cell, index) => (isSecondaryColumn(cell) ? index : -1))
        .filter((index) => index >= 0);
      expect(hiddenCells).toEqual([5, 6, 8]);
      expect(within(row).getByRole('button', { name: 'Result history' })).toBeVisible();
    }
  });

  it('shows the canonical value and unit beside the reported ones', async () => {
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [
        {
          ...results[0],
          value_numeric: 1000,
          unit_symbol: 'mg/L',
          canonical_value_numeric: 1,
          canonical_unit_symbol: 'g/L',
          canonical_status: 'converted',
        },
      ],
      total: 1,
      truncated: false,
    });

    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Glucose')).toBeInTheDocument());
    const cells = Array.from(assayTable().getAllByRole('row')[1].querySelectorAll('td'));
    expect(cells[3].textContent).toBe('1');
    expect(cells[4].textContent).toBe('g/L');
    expect(cells[5].textContent).toBe('1000 mg/L');
    expect(screen.getByRole('columnheader', { name: 'Reported' })).toBeInTheDocument();
  });

  it('shows a censored result as its bound behind the sign, reported value too', async () => {
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [
        {
          ...results[0],
          value_numeric: 10040,
          unit_symbol: 'mg/L',
          censoring: 'left',
          canonical_value_numeric: 10.04,
          canonical_unit_symbol: 'g/L',
          canonical_status: 'converted',
        },
        { ...results[1], value_numeric: 0.264, censoring: 'right' },
      ],
      total: 2,
      truncated: false,
    });

    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Glucose')).toBeInTheDocument());
    const [lactate, glucose] = assayTable()
      .getAllByRole('row')
      .slice(1)
      .map((row) => Array.from(row.querySelectorAll('td')).map((cell) => cell.textContent));
    expect(lactate[3]).toBe('> 0.264');
    expect(glucose[3]).toBe('< 10.04');
    expect(glucose[5]).toBe('< 10040 mg/L');
  });

  it('keeps the pagination controls on as many lines as they need', async () => {
    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Glucose')).toBeInTheDocument());

    const previous = screen.getByRole('button', { name: 'Previous' });
    expect(previous.parentElement).toHaveClass('flex-wrap');
  });

  it('shows an empty state when there are no assay results', async () => {
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [],
      total: 0,
      truncated: false,
    });

    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    expect(await screen.findByText('No assay results recorded for this run.')).toBeInTheDocument();
  });

  it('withholds manual entry until samples for the current run are loaded', async () => {
    const pendingSamples =
      Promise.withResolvers<Awaited<ReturnType<typeof samplesAPI.listAllRun>>>();
    const pendingResults =
      Promise.withResolvers<Awaited<ReturnType<typeof assayResultsAPI.listAllRun>>>();
    vi.mocked(samplesAPI.listAllRun).mockReturnValueOnce(pendingSamples.promise);
    vi.mocked(assayResultsAPI.listAllRun).mockReturnValueOnce(pendingResults.promise);

    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    expect(screen.queryByRole('button', { name: 'Save assay result' })).not.toBeInTheDocument();

    await act(async () => {
      pendingSamples.resolve({ items: samples, total: 2, truncated: false });
      pendingResults.resolve({ items: results, total: 2, truncated: false });
    });

    await openEntryForm();
    expect(screen.getByRole('button', { name: 'Save assay result' })).toBeInTheDocument();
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
    });

    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Analyte 000')).toBeInTheDocument());
    expect(assayTable().getAllByRole('row')).toHaveLength(101);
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
    });
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: results,
      total: 5100,
      truncated: true,
    });

    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    expect(await screen.findByText(/Assay data is incomplete/)).toHaveTextContent(
      'Loaded 2 of 5100 results. Loaded 2 of 5200 samples.'
    );
  });

  it('ignores a superseded load after the run changes', async () => {
    const oldSamples = Promise.withResolvers<Awaited<ReturnType<typeof samplesAPI.listAllRun>>>();
    const oldResults =
      Promise.withResolvers<Awaited<ReturnType<typeof assayResultsAPI.listAllRun>>>();
    vi.mocked(samplesAPI.listAllRun)
      .mockReturnValueOnce(oldSamples.promise)
      .mockResolvedValueOnce({ items: samples, total: 2, truncated: false });
    vi.mocked(assayResultsAPI.listAllRun)
      .mockReturnValueOnce(oldResults.promise)
      .mockResolvedValueOnce({ items: results, total: 2, truncated: false });
    const { rerender } = renderTab(<AssaysTab runId="old-run" onAssaysChanged={vi.fn()} />);

    rerender(<AssaysTab runId="new-run" onAssaysChanged={vi.fn()} />);
    await waitFor(() => expect(screen.getByText('Glucose')).toBeInTheDocument());

    await act(async () => {
      oldSamples.resolve({
        items: [{ ...samples[0], sample_code: 'STALE-SAMPLE' }],
        total: 1,
        truncated: false,
      });
      oldResults.resolve({
        items: [{ ...results[0], metric_display_name: 'Stale analyte' }],
        total: 1,
        truncated: false,
      });
      await Promise.all([oldSamples.promise, oldResults.promise]);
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
    });
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [...results, laterResult],
      total: 501,
      truncated: false,
    });
    vi.mocked(metricsAPI.list).mockResolvedValue({
      total: 1,
      metrics: [
        metricFixture('glucose', 'Glucose', {
          id: 'm1',
          measurement_category: 'offline_assay',
          default_unit_id: GRAMS_PER_LITRE_ID,
          is_timeseries: false,
          is_active: true,
          is_reviewed: true,
          updated_at: '2026-06-01T00:00:00Z',
        }),
      ],
    });
    vi.mocked(assayResultsAPI.create).mockResolvedValue(
      commandReceipt('assay_result.create', 'assay_result', 'new-result', '3')
    );

    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    expect(await screen.findByText('Later-page glucose')).toBeInTheDocument();
    await openEntryForm();
    await userEvent.type(screen.getByLabelText('Sample code'), 'S-501');
    await userEvent.type(screen.getByLabelText('Sample time (h)'), '24');
    await chooseAnalyte('Glucose');
    await userEvent.type(screen.getByLabelText('Value'), '3.3');
    await userEvent.click(screen.getByRole('button', { name: 'Save assay result' }));

    await waitFor(() => expect(assayResultsAPI.create).toHaveBeenCalled());
    expect(samplesAPI.create).not.toHaveBeenCalled();
    expect(assayResultsAPI.create).toHaveBeenCalledWith(
      's501',
      expect.objectContaining({ unit_symbol: 'g/L' }),
      expect.any(String)
    );
  });

  it('shows the saved assay, refreshes the tab count and notifies the parent', async () => {
    vi.mocked(metricsAPI.list).mockResolvedValue({
      total: 1,
      metrics: [
        metricFixture('glucose', 'Glucose', {
          id: 'm1',
          measurement_category: 'offline_assay',
          default_unit_id: GRAMS_PER_LITRE_ID,
          is_timeseries: false,
          is_active: true,
          is_reviewed: true,
          updated_at: '2026-06-01T00:00:00Z',
        }),
      ],
    });
    vi.mocked(samplesAPI.create).mockResolvedValue(
      commandReceipt('sample.create', 'sample', 's-new', '10')
    );
    vi.mocked(assayResultsAPI.create).mockResolvedValue(
      commandReceipt('assay_result.create', 'assay_result', 'r-new', '11')
    );
    vi.mocked(samplesAPI.listAllRun).mockResolvedValueOnce({
      items: samples,
      total: 2,
      truncated: false,
    });
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValueOnce({
      items: results,
      total: 2,
      truncated: false,
    });
    vi.mocked(samplesAPI.listAllRun).mockResolvedValue({
      items: [
        ...samples,
        { ...samples[0], id: 's-new', sample_code: 'S-100', sample_time_hours: 48 },
      ],
      total: 3,
      truncated: false,
    });
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [...results, { ...results[0], id: 'r-new', sample_id: 's-new', value_numeric: 3.3 }],
      total: 3,
      truncated: false,
    });
    const onAssaysChanged = vi.fn();
    const client = createTestQueryClient();
    const countKey = ['run-assay-count', 'person:workspace', RUN_ID];
    client.setQueryData(countKey, 2);

    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={onAssaysChanged} />, client);

    await openEntryForm();
    await userEvent.type(screen.getByLabelText('Sample code'), 'S-100');
    await userEvent.type(screen.getByLabelText('Sample time (h)'), '48');
    await chooseAnalyte('Glucose');
    await userEvent.type(screen.getByLabelText('Value'), '3.3');
    await userEvent.click(screen.getByRole('button', { name: 'Save assay result' }));

    await waitFor(() => expect(onAssaysChanged).toHaveBeenCalledWith('11'));
    expect(assayTable().getByText('S-100')).toBeInTheDocument();
    expect(screen.getByText('Showing 1–3 of 3 loaded results (3 total)')).toBeInTheDocument();
    expect(client.getQueryState(countKey)?.isInvalidated).toBe(true);
  });
  it('keeps the entry form behind its button once results exist', async () => {
    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    const toggle = await screen.findByRole('button', { name: 'Add assay result' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByLabelText('Sample code')).not.toBeVisible();

    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await userEvent.type(screen.getByLabelText('Sample code'), 'S-123');

    await userEvent.click(toggle);
    expect(screen.getByLabelText('Sample code')).not.toBeVisible();

    await userEvent.click(toggle);
    expect(screen.getByLabelText('Sample code')).toHaveValue('S-123');
  });

  it('shows the entry form directly when the run has no results', async () => {
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [],
      total: 0,
      truncated: false,
    });

    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    expect(await screen.findByLabelText('Sample code')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add assay result' })).not.toBeInTheDocument();
  });

  it.each([
    ['with results', 2],
    ['without results', 0],
  ])('offers a viewer no assay entry on a run %s', async (_label, count) => {
    session.role = 'viewer';
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: results.slice(0, count),
      total: count,
      truncated: false,
    });

    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    const shown = count ? 'S-002' : 'No assay results recorded for this run.';
    expect((await screen.findAllByText(shown)).length).toBeGreaterThan(0);
    expect(screen.queryByRole('button', { name: 'Add assay result' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Sample code')).not.toBeInTheDocument();
  });

  it('reports the sort state of every sortable header', async () => {
    renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

    await waitFor(() => expect(screen.getByText('Glucose')).toBeInTheDocument());
    const sortStates = () =>
      Object.fromEntries(
        assayTable()
          .getAllByRole('columnheader')
          .filter((head) => head.hasAttribute('aria-sort'))
          .map((head) => [head.textContent, head.getAttribute('aria-sort')])
      );
    expect(sortStates()).toEqual({
      Sample: 'none',
      'Time (h)': 'ascending',
      Analyte: 'none',
      Value: 'none',
      Quality: 'none',
      Created: 'none',
    });

    await userEvent.click(screen.getByRole('button', { name: 'Sort by Analyte' }));
    await userEvent.click(screen.getByRole('button', { name: 'Sort by Analyte' }));
    expect(sortStates()).toMatchObject({ 'Time (h)': 'none', Analyte: 'descending' });
  });

  describe('in a phone-width column', () => {
    const desktopWidth = window.innerWidth;
    beforeEach(() => {
      window.innerWidth = 390;
    });
    afterEach(() => {
      window.innerWidth = desktopWidth;
    });

    it('leads each result with analyte, value and unit, details one tap away', async () => {
      vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
        items: [{ ...results[0], method: 'HPLC', dilution_factor: 20 }],
        total: 1,
        truncated: false,
      });

      renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

      const list = await screen.findByRole('list', { name: 'Assay results' });
      expect(screen.queryByRole('table', { name: 'Assay results' })).not.toBeInTheDocument();
      const [item] = within(list).getAllByRole('listitem');
      expect(item).toHaveTextContent(/^Glucose4\.2 g\/L/);
      expect(within(item).getByText('S-002')).toBeInTheDocument();
      expect(within(item).getByText('24 h')).toBeInTheDocument();
      expect(within(item).queryByText('HPLC')).not.toBeInTheDocument();

      await userEvent.click(
        within(item).getByRole('button', { name: 'Details for Glucose, sample S-002' })
      );
      expect(within(item).getByText('HPLC')).toBeInTheDocument();
      expect(within(item).getByText('20')).toBeInTheDocument();
    });

    it('leads a censored result with its bound behind the sign', async () => {
      vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
        items: [{ ...results[0], value_numeric: 10.04, censoring: 'left' }],
        total: 1,
        truncated: false,
      });

      renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

      const list = await screen.findByRole('list', { name: 'Assay results' });
      const [item] = within(list).getAllByRole('listitem');
      expect(item).toHaveTextContent(/^Glucose< 10\.04 g\/L/);
    });

    it('reverses the list from the sort direction button', async () => {
      renderTab(<AssaysTab runId={RUN_ID} onAssaysChanged={vi.fn()} />);

      const list = await screen.findByRole('list', { name: 'Assay results' });
      const analytes = () =>
        within(list)
          .getAllByRole('listitem')
          .map((item) => item.textContent?.match(/^(Glucose|Lactate)/)?.[0]);
      expect(analytes()).toEqual(['Lactate', 'Glucose']);

      await userEvent.click(screen.getByRole('button', { name: 'Ascending' }));
      expect(analytes()).toEqual(['Glucose', 'Lactate']);
      expect(screen.getByRole('button', { name: 'Descending' })).toBeInTheDocument();
    });
  });
});
