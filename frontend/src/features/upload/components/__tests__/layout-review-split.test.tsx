import { useQuery } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { type ApiFetchStub, deferredReply, inTurn, refusal } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { runListItemFixture } from '@/__tests__/fixtures/run';
import { testQueryWrapper } from '@/__tests__/query-client';
import { renderApp } from '@/__tests__/test-app';
import {
  PLATE,
  STAGED_ID,
  seriesListing,
  splitOutcome,
  splitReceipt,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import { type SourceFileSplit, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { makeQueryClient } from '@/lib/query-client';
import type { SourceFileSplitBody } from '@/lib/validation/source-file-splits.schema';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import { serveStudy, unit } from '../../__tests__/destination-fixtures';
import { READ_SPLIT, replayKey, SERIES, SPLIT, stubUploadApi } from '../../__tests__/upload-api';
import { splitRequest } from '../../lib/layout-split';
import { LayoutReviewSplit } from '../layout-review-split';
import { SplitOutcome } from '../layout-review-split-outcome';

const RUN = '44444444-4444-4444-8444-444444444444';
const STUDY = '55555555-5555-4555-8555-555555555555';
const UNIT = '66666666-6666-4666-8666-666666666666';
const PROFILE: LayoutFields = {
  grammar_version: 1,
  columns: [
    { role: 'time', time: { kind: 'elapsed', unit: 'h' } },
    { role: 'value', time_column: 0 },
    { role: 'series_key' },
  ],
  series: null,
  target: 'timeseries',
};

const RUN_LIST = {
  runs: [runListItemFixture({ id: RUN, name: 'Batch 7' })],
  total: 1,
  limit: 20,
  offset: 0,
};

const study = experimentFixture({ id: STUDY, name: 'Feed screen', record_revision: '3' });

let api: ApiFetchStub;

/** Lists `study` with one planned unit; opening it reads `opened`. */
function serveFeedScreen(opened = study) {
  serveStudy(api, study, [unit(UNIT, { label: 'Vessel B' })]);
  api.on('get', '/api/experiments/{experiment_id}', opened);
}

function openSplit(labels: string[], first?: Response, wrapper = testQueryWrapper()) {
  const listing = seriesListing(labels);
  api.on('post', SERIES, first ? inTurn(first, listing) : listing);
  render(
    <LayoutReviewSplit
      stagedId={STAGED_ID}
      stem="plate"
      profile={PROFILE}
      timezone="UTC"
      onBack={vi.fn()}
    />,
    { wrapper }
  );
}

const destination = (label: string) =>
  screen.getByRole('combobox', { name: `Destination of ${label}` });

function Outcome() {
  const outcome = useQuery({
    queryKey: ['source-file-split'],
    queryFn: () => sourceFilesAPI.readSplit('split-1'),
  });
  return <SplitOutcome outcome={outcome} />;
}

beforeEach(() => {
  api = stubUploadApi();
  api.on('post', SPLIT, splitReceipt);
});

it('sends 96 wells to new runs in one request', async () => {
  api.on('get', READ_SPLIT, deferredReply<SourceFileSplit>().promise);
  openSplit(PLATE);

  fireEvent.click(await screen.findByRole('button', { name: 'New run for each empty row' }));
  fireEvent.click(screen.getByRole('button', { name: 'Split into 96 runs' }));

  await waitFor(() => expect(api.requestsTo('get', READ_SPLIT)).toHaveLength(1));
  const [split, ...others] = api.requestsTo('post', SPLIT);
  expect(others).toEqual([]);
  expect(split.pathParams).toEqual({ source_file_id: STAGED_ID });
  expect(replayKey(split)).toEqual(expect.any(String));
  const body = split.body as SourceFileSplitBody;
  expect(body).toMatchObject({ layout_profile: PROFILE, timezone: 'UTC', experiment_etags: {} });
  expect(body.rows).toHaveLength(96);
  expect(body.rows[13]).toEqual({ series: 'B02', new_run_name: 'plate B02' });
});

it('refuses two rows naming the same new run before anything is sent', async () => {
  openSplit(['R1', 'R2', 'R3']);
  fireEvent.change(await screen.findByRole('combobox', { name: 'Destination of R1' }), {
    target: { value: 'new' },
  });
  fireEvent.change(destination('R2'), { target: { value: 'new' } });
  fireEvent.change(screen.getByRole('textbox', { name: 'New run name of R2' }), {
    target: { value: 'plate R1' },
  });

  expect(destination('R1')).toHaveAccessibleDescription(
    'Another row names this new run. Give each run a different name.'
  );
  expect(destination('R2')).toHaveAccessibleDescription(
    'Another row names this new run. Give each run a different name.'
  );
  expect(destination('R3')).toHaveAccessibleDescription('');
  const submit = screen.getByRole('button', { name: 'Split into 2 runs' });
  expect(submit).toBeDisabled();
  expect(submit).toHaveAccessibleDescription('Fix the marked rows.');
  expect(api.requestsTo('post', SPLIT)).toEqual([]);
});

it('shows why the series failed to load and reads them again on retry', async () => {
  openSplit(['R1'], refusal(500, 'Series unavailable'));

  expect(await screen.findByText('Series unavailable')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('combobox', { name: 'Destination of R1' })).toBeVisible();
});

it('refreshes the available runs when the picker reopens', async () => {
  const latest = runListItemFixture({ name: 'Pilot-30' });
  api.on(
    'get',
    '/api/runs',
    inTurn(RUN_LIST, { ...RUN_LIST, runs: [...RUN_LIST.runs, latest], total: 2 })
  );
  openSplit(['R1'], undefined, testQueryWrapper(makeQueryClient()));
  fireEvent.change(await screen.findByRole('combobox', { name: 'Destination of R1' }), {
    target: { value: 'run' },
  });
  fireEvent.click(await screen.findByRole('radio', { name: 'Batch 7' }));
  fireEvent.click(screen.getByRole('button', { name: 'Use this run' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Change' }));
  expect(await screen.findByRole('radio', { name: 'Pilot-30' })).toBeVisible();
});

it('shows why the run list failed and loads it again on retry', async () => {
  const failure = refusal(500, 'Run list unavailable');
  api.on('get', '/api/runs', inTurn(failure, failure, RUN_LIST));
  openSplit(['R1']);
  fireEvent.change(await screen.findByRole('combobox', { name: 'Destination of R1' }), {
    target: { value: 'run' },
  });
  const dialog = within(await screen.findByRole('dialog', { name: 'Run for R1' }));

  expect(await dialog.findByText('Run list unavailable')).toBeVisible();
  fireEvent.click(dialog.getByRole('button', { name: 'Retry' }));
  expect(await dialog.findByRole('radio', { name: 'Batch 7' })).toBeVisible();
});

it('shows the rows the server refuses on those rows until they change', async () => {
  api.on(
    'post',
    SPLIT,
    refusal(422, {
      code: 'source_file_split_invalid',
      errors: [{ pointer: '/rows/1', code: 'run_name_taken', series: 'R2' }],
      error_total: 1,
    })
  );
  openSplit(['R1', 'R2']);
  fireEvent.click(await screen.findByRole('button', { name: 'New run for each empty row' }));
  fireEvent.click(screen.getByRole('button', { name: 'Split into 2 runs' }));

  const refused = 'The marked rows were refused. No run was created.';
  expect(await screen.findByText(refused)).toBeVisible();
  expect(destination('R2')).toHaveAccessibleDescription(
    'A run already has this name. Choose another name.'
  );
  expect(destination('R1')).toHaveAccessibleDescription('');
  fireEvent.change(screen.getByRole('textbox', { name: 'New run name of R2' }), {
    target: { value: 'plate R2 again' },
  });
  expect(destination('R2')).toHaveAccessibleDescription('');
  expect(screen.getByRole('button', { name: 'Split into 2 runs' })).toBeEnabled();
});

it('reads series into a run and a planned unit, and leaves the empty row out', async () => {
  api.on('get', '/api/runs', RUN_LIST);
  serveFeedScreen();
  openSplit(['R1', 'R2', 'R3']);

  fireEvent.change(await screen.findByRole('combobox', { name: 'Destination of R1' }), {
    target: { value: 'run' },
  });
  const runDialog = await screen.findByRole('dialog', { name: 'Run for R1' });
  fireEvent.click(await within(runDialog).findByRole('radio', { name: 'Batch 7' }));
  fireEvent.click(within(runDialog).getByRole('button', { name: 'Use this run' }));
  fireEvent.change(destination('R2'), { target: { value: 'unit' } });
  const unitDialog = await screen.findByRole('dialog', { name: 'Planned unit for R2' });
  fireEvent.click(await within(unitDialog).findByRole('radio', { name: /^Feed screen/ }));
  fireEvent.click(await within(unitDialog).findByRole('radio', { name: /^Vessel B/ }));
  const use = within(unitDialog).getByRole('button', { name: 'Use this unit' });
  await waitFor(() => expect(use).toBeEnabled());
  fireEvent.click(use);
  fireEvent.click(screen.getByRole('button', { name: 'Split into 2 runs' }));

  await waitFor(() => expect(api.requestsTo('post', SPLIT)).toHaveLength(1));
  expect(api.lastRequest('post', SPLIT).body).toMatchObject({
    rows: [
      { series: 'R1', run_id: RUN },
      { series: 'R2', destination: { experiment_id: STUDY, unit_id: UNIT } },
    ],
    experiment_etags: { [STUDY]: `"experiment:${STUDY}:3"` },
  });
});

const VESSELS = { R1: /^Vessel A/, R2: /^Vessel B/ };

async function chooseUnit(label: keyof typeof VESSELS) {
  const change = screen.queryByRole('button', { name: `Change destination of ${label}` });
  if (change) fireEvent.click(change);
  else fireEvent.change(destination(label), { target: { value: 'unit' } });
  const dialog = within(await screen.findByRole('dialog', { name: `Planned unit for ${label}` }));
  fireEvent.click(await dialog.findByRole('radio', { name: /^Feed screen/ }));
  fireEvent.click(await dialog.findByRole('radio', { name: VESSELS[label] }));
  const use = dialog.getByRole('button', { name: 'Use this unit' });
  await waitFor(() => expect(use).toBeEnabled());
  fireEvent.click(use);
}

it.each([
  ['first', 'R1', 'R2'],
  ['last', 'R2', 'R1'],
] as const)(
  'holds the split while the %s row has an older revision of the same study',
  async (_, older, newer) => {
    const units = [unit(RUN, { label: 'Vessel A' }), unit(UNIT, { label: 'Vessel B' })];
    serveStudy(api, study, units);
    openSplit(['R1', 'R2']);
    await screen.findByRole('combobox', { name: 'Destination of R1' });
    await chooseUnit(older);
    serveStudy(api, { ...study, record_revision: '4' }, units);
    await chooseUnit(newer);

    const changed = 'This study changed between choices. Choose its units again.';
    expect(destination('R1')).toHaveAccessibleDescription(changed);
    expect(destination('R2')).toHaveAccessibleDescription(changed);
    const submit = screen.getByRole('button', { name: 'Split into 2 runs' });
    expect(submit).toBeDisabled();
    expect(submit).toHaveAccessibleDescription('Fix the marked rows.');

    await chooseUnit(older);
    expect(submit).toBeEnabled();
    fireEvent.click(submit);
    await waitFor(() => expect(api.requestsTo('post', SPLIT)).toHaveLength(1));
    expect(api.lastRequest('post', SPLIT).body).toMatchObject({
      rows: [{ destination: { unit_id: RUN } }, { destination: { unit_id: UNIT } }],
      experiment_etags: { [STUDY]: `"experiment:${STUDY}:4"` },
    });
  }
);

it('builds a split of several studies at their own revisions, and of one study at one', () => {
  const placed = (experimentId: string, unitId: string, etag: string) => ({
    label: unitId,
    rowCount: 1,
    place: { kind: 'unit' as const, unit: { experimentId, unitId, label: unitId, etag } },
  });
  const rows = [placed(STUDY, 'a', '"3"'), placed(STUDY, 'b', '"3"'), placed(RUN, 'c', '"9"')];
  expect(splitRequest(rows, PROFILE, null).experiment_etags).toEqual({
    [STUDY]: '"3"',
    [RUN]: '"9"',
  });

  const mixed = [...rows, placed(STUDY, 'd', '"4"')];
  for (const order of [mixed, mixed.toReversed()]) {
    expect(() => splitRequest(order, PROFILE, null)).toThrow('This study changed');
  }
});

it.each(['__proto__', 'paused'])(
  'keeps Use this unit unavailable when refreshed study state is %s',
  async (status) => {
    const paused = structuredClone(study);
    Reflect.set(paused, 'status', status);
    serveFeedScreen(paused);
    openSplit(['R1', 'R2']);

    fireEvent.change(await screen.findByRole('combobox', { name: 'Destination of R1' }), {
      target: { value: 'unit' },
    });
    const dialog = within(await screen.findByRole('dialog', { name: 'Planned unit for R1' }));
    fireEvent.click(await dialog.findByRole('radio', { name: /^Feed screen/ }));
    fireEvent.click(await dialog.findByRole('radio', { name: /^Vessel B/ }));
    expect(
      await dialog.findByText('Unknown experiment status. Uploads are unavailable.')
    ).toBeVisible();
    expect(dialog.getByText('Unknown', { exact: true })).toBeVisible();
    expect(dialog.getByRole('button', { name: 'Use this unit' })).toBeDisabled();
    expect(api.requestsTo('post', SPLIT)).toEqual([]);
  }
);

it('shows why the outcome failed to load and reads it again on retry', async () => {
  api.on(
    'get',
    READ_SPLIT,
    inTurn(refusal(500, 'Split outcome unavailable'), splitOutcome(PLATE, {}))
  );
  await renderApp(<Outcome />);

  expect(await screen.findByText('Split outcome unavailable')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('table', { name: 'Series outcomes' })).toBeVisible();
});

it('shows one file note for a workbook split into several runs', async () => {
  const outcome: SourceFileSplit = {
    ...splitOutcome(['A01', 'A02'], {}),
    filename: 'plate.xlsx',
    excel_time_rows: [2, 5],
  };
  api.on('get', READ_SPLIT, outcome);
  await renderApp(<Outcome />);

  const note = await screen.findByText(/less than 1 millisecond apart/);
  expect(note).toHaveTextContent('Rows 2 and 5 in plate.xlsx');
  expect(note).toHaveTextContent('CSV or ISO-8601 text');
});

it('shows each of 96 series with its run and outcome, failures grouped by reason', async () => {
  const failed = {
    B03: 'value_not_numeric',
    C07: 'value_not_numeric',
    H12: 'no_rows_parsed',
  };
  api.on('get', READ_SPLIT, splitOutcome(PLATE, failed));
  await renderApp(<Outcome />);

  const failures = within(await screen.findByRole('region', { name: 'Failed series' }));
  const reasons = failures.getAllByRole('listitem');
  expect(reasons.map((reason) => reason.textContent)).toEqual([
    'A reading is not a number. Leave the cell blank if there is no reading. If the column holds names, such as vessels, choose “Another layout, reviewed”. · 2B03, C07',
    'No measurement rows were found. Check the header and the first row of data. · 1H12',
  ]);
  const rows = within(screen.getByRole('table', { name: 'Series outcomes' })).getAllByRole('row');
  expect(rows).toHaveLength(97);
  expect(within(rows[15]).getByText('Cell C9 of B03 is not a number')).toBeVisible();
  expect(within(rows[16]).getByRole('link', { name: 'plate B04' })).toHaveAttribute(
    'href',
    expect.stringMatching(/^\/runs\//)
  );
});

it('asks for the other selected vessel and sends its row choice', async () => {
  api.on('post', SERIES, seriesListing(['A', 'B']));
  api.on('get', READ_SPLIT, deferredReply<SourceFileSplit>().promise);
  render(
    <LayoutReviewSplit
      stagedId={STAGED_ID}
      stem="plate"
      profile={PROFILE}
      timezone="UTC"
      onBack={vi.fn()}
      recovery={{
        recovering: false,
        questions: [
          {
            id: 'q2',
            kind: 'sample_result',
            columns: [1],
            per_column: false,
            evidence: [{ row: 5, column: 2, text: 'B' }],
            options: [5, 6].map((row) => ({
              id: String(row),
              label: 'Row ' + row,
              sets: { 'row_choices.other': row },
              table: null,
              explains: null,
            })),
          },
        ],
      }}
    />,
    { wrapper: testQueryWrapper() }
  );
  fireEvent.click(await screen.findByRole('button', { name: 'New run for each empty row' }));
  const send = screen.getByRole('button', { name: 'Split into 2 runs' });
  expect(send).toBeDisabled();
  fireEvent.click(screen.getByRole('radio', { name: 'Row 6' }));
  fireEvent.click(send);
  await waitFor(() =>
    expect(api.requestsTo('post', SPLIT)[0]?.body).toMatchObject({
      layout_profile: { row_choices: { other: 6 } },
    })
  );
});
