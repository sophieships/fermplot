import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import { type ApiFetchStub, deferredReply, inTurn, refusal } from '@/__tests__/fetch-stub';
import { makeAssay, makeSample } from '@/__tests__/fixtures/run';
import type { AssayResultRead, SampleReceipt } from '@/lib/api/endpoints/samples';
import { AssaysTab } from '../assays-tab';
import {
  assayPosted,
  assayReceipt,
  chooseAnalyte,
  openAnalytes,
  pinReaderZone,
  RESULTS,
  RUN_ID,
  renderAssays,
  resultPage,
  SAMPLE_RESULTS,
  SAMPLES,
  samplePage,
  save,
  serveCommands,
} from './assay-entry-form-fixtures';

type ResultPage = ReturnType<typeof resultPage>;
type SamplePage = ReturnType<typeof samplePage>;

const samples = [
  makeSample({ id: 's1', run_id: RUN_ID, sample_time_hours: 2 }),
  makeSample({ id: 's2', run_id: RUN_ID, sample_code: 'S-002', sample_time_hours: 24 }),
];

function result(overrides: Partial<AssayResultRead>) {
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

const glucose = result({
  id: 'r1',
  sample_id: 's2',
  measurement_type_id: 'm1',
  metric_code: 'glucose',
  metric_display_name: 'Glucose',
  value_numeric: 4.2,
});
const lactate = result({
  id: 'r2',
  sample_id: 's1',
  measurement_type_id: 'm2',
  metric_code: 'lactate',
  metric_display_name: 'Lactate',
  value_numeric: 1.1,
});

let api: ApiFetchStub;
const serveResults = (...results: AssayResultRead[]) => api.on('get', RESULTS, resultPage(results));

const assayTable = () => within(screen.getByRole('table', { name: 'Assay results' }));
/** The cell texts of each result, once the table is drawn. */
async function resultRows() {
  await screen.findByRole('table', { name: 'Assay results' });
  const [, ...rows] = assayTable().getAllByRole('row');
  return rows.map((row) =>
    within(row)
      .getAllByRole('cell')
      .map((cell) => cell.textContent)
  );
}
const analytes = async () => (await resultRows()).map((cells) => cells[2]);

async function enterResult(code: string, hours: string) {
  await userEvent.click(await screen.findByRole('button', { name: 'Add assay result' }));
  await userEvent.type(screen.getByLabelText('Sample code'), code);
  await userEvent.type(screen.getByLabelText(/sample time/i), hours);
  await openAnalytes();
  await chooseAnalyte('Glucose');
  await userEvent.type(screen.getByLabelText('Value'), '3.3');
  await save();
}

pinReaderZone();

beforeEach(() => {
  api = serveCommands();
  api.on('get', SAMPLES, samplePage(samples));
  serveResults(glucose, lactate);
});

describe('the results table', () => {
  it('joins results with their sample time and re-sorts from its headers', async () => {
    await renderAssays();
    expect(await analytes()).toEqual(['Lactate', 'Glucose']);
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

    await userEvent.click(screen.getByRole('button', { name: 'Sort by Time (h)' }));
    expect(await analytes()).toEqual(['Glucose', 'Lactate']);

    const byAnalyte = screen.getByRole('button', { name: 'Sort by Analyte' });
    await userEvent.click(byAnalyte);
    expect(await analytes()).toEqual(['Glucose', 'Lactate']);
    await userEvent.click(byAnalyte);
    expect(await analytes()).toEqual(['Lactate', 'Glucose']);
    expect(sortStates()).toMatchObject({ 'Time (h)': 'none', Analyte: 'descending' });
  });

  it("shows when a result was created on the reader's clock", async () => {
    serveResults({ ...glucose, created_at: '2025-02-19T20:00:00Z' });
    await renderAssays();
    expect(await screen.findByText('19 Feb 2025, 15:00 GMT-5')).toBeInTheDocument();
  });

  it('shows neutral placeholders for unfamiliar assay flags', async () => {
    serveResults({
      ...glucose,
      quality: 'provisional' as AssayResultRead['quality'],
      censoring: 'interval' as AssayResultRead['censoring'],
    });
    await renderAssays();

    const [cells] = await resultRows();
    expect(cells[3]).toBe('--');
    expect(screen.getByText('Unknown quality')).toBeInTheDocument();
  });

  it('renders placeholders for join misses and text-only values', async () => {
    api.on('get', SAMPLES, samplePage([]));
    serveResults(
      result({ metric_display_name: 'Observation', value_text: 'clear', unit_symbol: null })
    );
    await renderAssays();
    expect((await resultRows())[0].slice(0, 5)).toEqual(['--', '--', 'Observation', 'clear', '--']);
  });

  it('shows structured values as JSON and leaves the marker to absent ones', async () => {
    serveResults(
      result({ id: 'o', metric_display_name: 'Peaks', value_json: { area: [1.5, null] } }),
      result({ id: 'l', metric_display_name: 'Trace', value_json: [0.1, 'low'] }),
      result({ id: 'e', metric_display_name: 'Empty', value_json: [] }),
      result({ id: 'a', metric_display_name: 'Absent' })
    );
    await renderAssays();

    const shown = (await resultRows()).map((cells) => [cells[2], cells[3]]);
    expect(Object.fromEntries(shown)).toEqual({
      Peaks: '{"area":[1.5,null]}',
      Trace: '[0.1,"low"]',
      Empty: '[]',
      Absent: '--',
    });
  });

  it('renders each quality flag as a glyph and a label, never the raw enum', async () => {
    serveResults(
      ...(['good', 'suspect', 'bad'] as const).map((quality, index) =>
        result({ id: `q${index}`, sample_id: 's1', value_numeric: index, quality })
      )
    );
    await renderAssays();

    expect((await resultRows()).map((cells) => cells[7])).toEqual(['✓Good', '!Suspect', '✕Bad']);
    for (const glyph of ['✓', '!', '✕'])
      expect(assayTable().getByText(glyph)).toHaveAttribute('aria-hidden', 'true');
    expect(screen.queryByText('suspect')).not.toBeInTheDocument();
  });

  it('shows the canonical value and unit beside the reported ones', async () => {
    serveResults({
      ...glucose,
      value_numeric: 1000,
      unit_symbol: 'mg/L',
      canonical_value_numeric: 1,
      canonical_unit_symbol: 'g/L',
      canonical_status: 'converted',
    });
    await renderAssays();

    expect((await resultRows())[0].slice(3, 6)).toEqual(['1', 'g/L', '1000 mg/L']);
    expect(screen.getByRole('columnheader', { name: 'Reported' })).toBeInTheDocument();
  });

  it('shows a censored result as its bound behind the sign, reported value too', async () => {
    serveResults(
      {
        ...glucose,
        value_numeric: 10040,
        unit_symbol: 'mg/L',
        censoring: 'left',
        canonical_value_numeric: 10.04,
        canonical_unit_symbol: 'g/L',
        canonical_status: 'converted',
      },
      { ...lactate, value_numeric: 0.264, censoring: 'right' }
    );
    await renderAssays();

    const [lactateCells, glucoseCells] = await resultRows();
    expect(lactateCells[3]).toBe('> 0.264');
    expect(glucoseCells[3]).toBe('< 10.04');
    expect(glucoseCells[5]).toBe('< 10040 mg/L');
  });

  it('pages at 100 rows and resets after sorting', async () => {
    serveResults(
      ...Array.from({ length: 101 }, (_, index) => ({
        ...glucose,
        id: `result-${index}`,
        metric_display_name: `Analyte ${index.toString().padStart(3, '0')}`,
      }))
    );
    await renderAssays();

    expect(await resultRows()).toHaveLength(100);
    expect(screen.getByText('Analyte 000')).toBeInTheDocument();
    expect(screen.queryByText('Analyte 100')).not.toBeInTheDocument();
    expect(screen.getByText('Showing 1–100 of 101 loaded results (101 total)')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(screen.getByText('Analyte 100')).toBeInTheDocument();
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Sort by Analyte' }));
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument();
    expect(screen.queryByText('Analyte 100')).not.toBeInTheDocument();
  });
});

describe('loading', () => {
  it('reports a failed results read and reads again on retry', async () => {
    api.on('get', RESULTS, inTurn(refusal(500, 'Results are offline.'), resultPage([glucose])));
    await renderAssays();

    expect(await screen.findByRole('alert')).toHaveTextContent('Results are offline.');
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await analytes()).toEqual(['Glucose']);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('shows loaded and total counts when bounded data is incomplete', async () => {
    api.on('get', SAMPLES, samplePage(samples, { total: 5200 }));
    api.on('get', RESULTS, resultPage([glucose, lactate], { total: 5100 }));
    await renderAssays();

    expect(await screen.findByText(/Assay data is incomplete/)).toHaveTextContent(
      'Loaded 2 of 5100 results. Loaded 2 of 5200 samples.'
    );
  });

  it('ignores a superseded load after the run changes', async () => {
    const [oldSamples, oldResults] = [deferredReply<SamplePage>(), deferredReply<ResultPage>()];
    const isOld = (params: Record<string, string>) => params.run_id === RUN_ID;
    api.on('get', SAMPLES, ({ pathParams }) =>
      isOld(pathParams) ? oldSamples.promise : samplePage(samples)
    );
    api.on('get', RESULTS, ({ pathParams }) =>
      isOld(pathParams) ? oldResults.promise : resultPage([glucose])
    );
    const { rerender } = await renderAssays();

    rerender(<AssaysTab runId="new-run" onAssaysChanged={vi.fn()} />);
    expect(await analytes()).toEqual(['Glucose']);
    await act(async () => {
      oldSamples.resolve(samplePage([{ ...samples[0], sample_code: 'STALE-SAMPLE' }]));
      oldResults.resolve(resultPage([{ ...glucose, metric_display_name: 'Stale analyte' }]));
    });

    expect(await analytes()).toEqual(['Glucose']);
    expect(screen.queryByText('STALE-SAMPLE')).not.toBeInTheDocument();
  });
});

it('lists each sample with its kind, and its storage label or temperature with its origin', async () => {
  api.on(
    'get',
    SAMPLES,
    samplePage([
      makeSample({ id: 's1', storage_condition: { label: 'Room temperature' } }),
      makeSample({ id: 's2', storage_condition: { temperature_c: 4, origin: 'lab_preset' } }),
      makeSample({ id: 's3', storage_condition: { temperature_c: 4.2, origin: 'measured' } }),
    ])
  );
  await renderAssays('viewer');

  const table = within(await screen.findByRole('table', { name: 'Samples' }));
  expect(table.getByText('Room temperature')).toBeInTheDocument();
  expect(table.getByText('4 °C (Lab preset)')).toBeInTheDocument();
  expect(table.getByText('4.2 °C (Measured)')).toBeInTheDocument();
  expect(table.getAllByText('Analytical sample')).toHaveLength(3);
  expect(table.getAllByText('Default')).toHaveLength(3);
});

describe('manual entry', () => {
  it('waits for the samples of the run', async () => {
    const pending = deferredReply<SamplePage>();
    api.on('get', SAMPLES, pending.promise);
    await renderAssays();
    await waitFor(() => expect(api.requestsTo('get', SAMPLES)).toHaveLength(1));
    expect(screen.queryByLabelText('Sample code')).not.toBeInTheDocument();

    await act(async () => pending.resolve(samplePage(samples)));
    await userEvent.click(await screen.findByRole('button', { name: 'Add assay result' }));
    expect(screen.getByRole('button', { name: 'Save assay result' })).toBeVisible();
  });

  it('lists a later-page result with its sample, and reuses that sample for a new entry', async () => {
    const later = { ...samples[1], id: 's501', sample_code: 'S-501' };
    api.on('get', SAMPLES, ({ query }) =>
      query.get('after_id') === 's2'
        ? samplePage([later], { total: 3 })
        : samplePage(samples, { total: 3, next: 's2' })
    );
    const laterResult = {
      ...lactate,
      id: 'r3',
      sample_id: 's501',
      metric_display_name: 'Glutamine',
    };
    api.on('get', RESULTS, ({ query }) =>
      query.get('after_id') === 'r2'
        ? resultPage([laterResult], { total: 3 })
        : resultPage([glucose, lactate], { total: 3, next: 'r2' })
    );
    await renderAssays();
    await waitFor(async () =>
      expect(await resultRows()).toContainEqual(expect.arrayContaining(['S-501', 'Glutamine']))
    );
    await enterResult('S-501', '24');

    expect(await screen.findByText('Assay result saved.')).toBeInTheDocument();
    expect(api.requestsTo('post', SAMPLES)).toHaveLength(0);
    expect(assayPosted(api)).toEqual(['s501', expect.objectContaining({ unit_symbol: 'g/L' })]);
  });

  it('shows the saved assay, refreshes the tab count and notifies the parent', async () => {
    api.on('post', SAMPLES, commandReceipt('sample.create', 'sample', 's-new', '10'));
    api.on('post', SAMPLE_RESULTS, () => {
      const added = { ...samples[0], id: 's-new', sample_code: 'S-100', sample_time_hours: 48 };
      api.on('get', SAMPLES, samplePage([...samples, added]));
      serveResults(glucose, lactate, { ...glucose, id: 'r-new', sample_id: 's-new' });
      return assayReceipt('11');
    });
    const { onAssaysChanged, queryClient } = await renderAssays();
    const countKey = ['run-assay-count', 'person:workspace', RUN_ID];
    queryClient.setQueryData(countKey, 2);
    await enterResult('S-100', '48');

    await waitFor(() => expect(onAssaysChanged).toHaveBeenCalledWith('11'));
    expect(assayTable().getByText('S-100')).toBeInTheDocument();
    expect(screen.getByText('Showing 1–3 of 3 loaded results (3 total)')).toBeInTheDocument();
    expect(queryClient.getQueryState(countKey)?.isInvalidated).toBe(true);
  });

  it('stays behind its button once results exist, and keeps a half-typed entry', async () => {
    await renderAssays();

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

  it.each([
    ['save', () => assayReceipt('11')],
    [
      'duplicate refusal',
      () =>
        refusal(409, {
          code: 'assay_result_exists',
          message: 'An assay result already exists for this sample, analyte, and method.',
          existing_result_id: 'dddddddd-dddd-dddd-dddd-dddddddddddd',
        }),
    ],
  ])('keeps a newer entry when the refresh after a %s fails and is retried', async (_, reply) => {
    const response = deferredReply<SampleReceipt>();
    api.on('post', SAMPLE_RESULTS, () => response.promise);
    await renderAssays();
    await enterResult('S-001', '2');
    await waitFor(() => expect(api.requestsTo('post', SAMPLE_RESULTS)).toHaveLength(1));

    const newer = [
      ['Sample code', 'S-003', 'S-003'],
      ['Value', '7.7', 7.7],
    ] as const;
    for (const [label, text] of newer) {
      await userEvent.clear(screen.getByLabelText(label));
      await userEvent.type(screen.getByLabelText(label), text);
    }
    const expectNewerEntry = () => {
      for (const [label, , shown] of newer) {
        expect(screen.getByLabelText(label)).toBeVisible();
        expect(screen.getByLabelText(label)).toHaveValue(shown);
      }
    };
    api.on('get', RESULTS, refusal(500, 'Results are offline.'));
    response.resolve(reply());

    expect(await screen.findByText('Results are offline.')).toBeVisible();
    expectNewerEntry();

    serveResults(glucose, lactate);
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await analytes()).toEqual(['Lactate', 'Glucose']);
    expect(screen.queryByText('Results are offline.')).not.toBeInTheDocument();
    expectNewerEntry();
  });

  it('is open at once when the run has no results', async () => {
    serveResults();
    await renderAssays();

    expect(await screen.findByLabelText('Sample code')).toBeVisible();
    expect(screen.getByText('No assay results recorded for this run.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add assay result' })).not.toBeInTheDocument();
  });

  it.each([
    ['with results', [glucose], 'Glucose'],
    ['without results', [], 'No assay results recorded for this run.'],
  ])('is not offered to a viewer on a run %s', async (_label, results, shown) => {
    serveResults(...results);
    await renderAssays('viewer');

    expect(await screen.findByText(shown)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add assay result' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Sample code')).not.toBeInTheDocument();
  });
});

describe('in a phone-width column', () => {
  const desktopWidth = window.innerWidth;
  beforeEach(() => {
    window.innerWidth = 390;
  });
  afterEach(() => {
    window.innerWidth = desktopWidth;
  });
  const items = async () =>
    within(await screen.findByRole('list', { name: 'Assay results' })).getAllByRole('listitem');

  it('leads each result with analyte, value and unit, details one tap away', async () => {
    serveResults({ ...glucose, method: 'HPLC', dilution_factor: 20 });
    await renderAssays();

    const [item] = await items();
    expect(screen.queryByRole('table', { name: 'Assay results' })).not.toBeInTheDocument();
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

  it('leads a structured result with its JSON', async () => {
    serveResults({ ...glucose, value_numeric: null, value_json: { area: [1.5, null] } });
    await renderAssays();

    const [item] = await items();
    expect(within(item).getByText('{"area":[1.5,null]}')).toBeInTheDocument();
    expect(within(item).queryByText('--')).not.toBeInTheDocument();
  });

  it('leads a censored result with its bound, and reverses from the sort direction button', async () => {
    serveResults({ ...glucose, value_numeric: 10.04, censoring: 'left' }, lactate);
    await renderAssays();

    const leads = async () => (await items()).map((item) => item.textContent?.split('S-0')[0]);
    expect(await leads()).toEqual(['Lactate1.1 g/L', 'Glucose< 10.04 g/L']);
    await userEvent.click(screen.getByRole('button', { name: 'Ascending' }));
    expect(await leads()).toEqual(['Glucose< 10.04 g/L', 'Lactate1.1 g/L']);
    expect(screen.getByRole('button', { name: 'Descending' })).toBeInTheDocument();
  });
});
