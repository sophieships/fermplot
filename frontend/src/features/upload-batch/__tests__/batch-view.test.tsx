import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { type ApiFetchStub, inTurn, refusal } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import type { StagedSourceFilePage } from '@/lib/api/endpoints/source-files';
import {
  approvedRevision,
  CLOCK,
  ELAPSED,
  fileId,
  fillCsv,
  fillTemplate,
  ingestButton,
  PROFILE,
  plannedUnit,
  profileRead,
  RUN,
  staged,
  UNITS,
  unitPage,
} from './batch-fixtures';
import {
  openBatch,
  PLAN,
  PROFILE_ROUTE,
  plans,
  REVISION_ROUTE,
  STAGED_FILES,
  stubBatchApi,
} from './batch-harness';

const STUDY = '55555555-5555-4555-8555-555555555555';
const UNIT = '66666666-6666-4666-8666-666666666666';
const STUDY_TAG = `"experiment:${STUDY}:3"`;

const destination = (name: string) =>
  screen.getByRole('combobox', { name: `Destination of ${name}` });
const runName = (name: string) => screen.getByRole('textbox', { name: `Run name of ${name}` });

let api: ApiFetchStub;

beforeEach(() => {
  api = stubBatchApi();
});

describe('BatchView planning', () => {
  it('fills each row from the template and leaves names it cannot settle empty', async () => {
    api.on(
      'get',
      STAGED_FILES,
      staged(['F1_a.csv', 'F2_b.csv', 'F3_c.csv', 'notes.csv', 'done.csv'], ['done.csv'])
    );
    await openBatch();
    await fillTemplate('{run}_{skip}.csv');

    await waitFor(() => expect(destination('F1_a.csv')).toHaveValue('run'));
    expect(within(destination('F1_a.csv').closest('tr')!).getByText('F1')).toBeVisible();
    expect(destination('F2_b.csv')).toHaveValue('new');
    expect(runName('F2_b.csv')).toHaveValue('F2');
    expect(destination('F3_c.csv')).toHaveValue('none');
    expect(destination('notes.csv')).toHaveValue('none');
    expect(
      screen.getByText(
        'Skipped: This file was already imported. Check the data library for the original.'
      )
    ).toBeVisible();
    expect(screen.queryByRole('combobox', { name: 'Destination of done.csv' })).toBeNull();
    expect(ingestButton()).toBeDisabled();
    expect(ingestButton()).toHaveAccessibleDescription('2 files need a destination.');
    expect(window.localStorage.setItem).toHaveBeenCalledWith(
      expect.stringContaining(`batch-template.${PROFILE}`),
      '{run}_{skip}.csv'
    );
  });

  it('fills the rows a CSV names, as the template would, and leaves the rest', async () => {
    api.on('get', STAGED_FILES, staged(['F1_a.csv', 'F2_b.csv', 'other.csv']));
    await openBatch();
    await fillCsv('file name,run\nF1_a.csv,F1\nF2_b.csv,Fresh run\n');

    await waitFor(() => expect(destination('F1_a.csv')).toHaveValue('run'));
    expect(destination('F2_b.csv')).toHaveValue('new');
    expect(runName('F2_b.csv')).toHaveValue('Fresh run');
    expect(destination('other.csv')).toHaveValue('none');
  });

  it.each([
    [
      'an unclosed quote',
      'file name,run\n"F1_a.csv,F1\nF2_b.csv,F2\n',
      'Row 2 of the CSV has a missing or misplaced quote.',
    ],
    [
      'an unclosed quote after a space',
      'F1_a.csv, "F1\nF2_b.csv,F2',
      'Row 1 of the CSV has a missing or misplaced quote.',
    ],
    [
      'a repeated file',
      'file name,run\nF1_a.csv,F1\nF2_b.csv,F2\nF1_a.csv,F9\n',
      'Rows 2, 4 of the CSV name the same file: F1_a.csv.',
    ],
    [
      'a name two staged files share',
      'file name,run\nF1_a.csv,F1\ntwin.csv,F1\n',
      'Several staged files are named twin.csv. Remove it from the CSV and choose their destinations in the table.',
    ],
  ])('refuses a CSV with %s and keeps every destination', async (_, text, message) => {
    api.on('get', STAGED_FILES, staged(['F1_a.csv', 'F2_b.csv', 'twin.csv', 'twin.csv']));
    await openBatch();
    fireEvent.change(await screen.findByRole('combobox', { name: 'Destination of F1_a.csv' }), {
      target: { value: 'new' },
    });
    fireEvent.change(runName('F1_a.csv'), { target: { value: 'By hand' } });
    await fillCsv(text);

    expect(await screen.findByText(message)).toBeVisible();
    expect(runName('F1_a.csv')).toHaveValue('By hand');
    expect(destination('F2_b.csv')).toHaveValue('none');
    for (const twin of screen.getAllByRole('combobox', { name: 'Destination of twin.csv' })) {
      expect(twin).toHaveValue('none');
    }
    expect(api.requestsTo('get', '/api/runs')).toEqual([]);
  });

  it('says why a CSV cannot fill', async () => {
    api.on('get', STAGED_FILES, staged(['F1_a.csv']));
    await openBatch();
    await fillCsv('file name,run\nF1_a.csv,\n');
    expect(await screen.findByText('Row 2 of the CSV needs a file name and a run.')).toBeVisible();
  });

  it('says why a template cannot fill', async () => {
    api.on('get', STAGED_FILES, staged(['F1_a.csv']));
    await openBatch();
    await fillTemplate('{vessel}.csv');
    expect(await screen.findByText('{vessel} is not a placeholder.')).toBeVisible();
    expect(api.requestsTo('get', '/api/runs')).toEqual([]);
  });

  it('holds ingest while two files name the same new run', async () => {
    api.on('get', STAGED_FILES, staged(['a.csv', 'b.csv']));
    await openBatch();
    fireEvent.change(await screen.findByRole('combobox', { name: 'Destination of a.csv' }), {
      target: { value: 'new' },
    });
    fireEvent.change(destination('b.csv'), { target: { value: 'new' } });
    fireEvent.change(runName('b.csv'), { target: { value: 'a' } });

    expect(destination('a.csv')).toHaveAccessibleDescription(
      'Another row names this new run. Give each run a different name.'
    );
    expect(destination('b.csv')).toHaveAccessibleDescription(
      'Another row names this new run. Give each run a different name.'
    );
    expect(ingestButton()).toBeDisabled();
    expect(ingestButton()).toHaveAccessibleDescription('2 files share a new run name.');
    expect(plans(api)).toEqual([]);
  });

  it('marks the rows a refused plan names', async () => {
    api.on(
      'post',
      PLAN,
      refusal(422, {
        code: 'source_file_batch_invalid',
        errors: [{ pointer: '/rows/1', code: 'run_name_taken', source_file_id: fileId(1) }],
        error_total: 1,
      })
    );
    api.on('get', STAGED_FILES, staged(['F1_a.csv', 'F2_b.csv']));
    await openBatch();
    await fillTemplate('{run}_{skip}.csv');
    await waitFor(() => expect(ingestButton()).toBeEnabled());
    fireEvent.click(ingestButton());

    expect(
      await screen.findByText('The marked rows were refused. Nothing was ingested.')
    ).toBeVisible();
    expect(destination('F2_b.csv')).toHaveAccessibleDescription(
      'A run already has this name. Choose another name.'
    );
    expect(destination('F1_a.csv')).toHaveAccessibleDescription('');
    expect(ingestButton()).toHaveAccessibleDescription('Fix the marked rows.');
    fireEvent.change(runName('F2_b.csv'), { target: { value: 'F2 again' } });
    expect(destination('F2_b.csv')).toHaveAccessibleDescription('');
    expect(ingestButton()).toBeEnabled();
  });

  it('asks for a zone only when the layout has clock times, with an override per file', async () => {
    api.on('get', REVISION_ROUTE, approvedRevision(CLOCK));
    api.on('get', STAGED_FILES, staged(['F1_a.csv', 'F2_b.csv']));
    await openBatch();
    expect(await screen.findByRole('combobox', { name: 'Timezone' })).toHaveValue('Europe/Berlin');
    await fillTemplate('{run}_{skip}.csv');
    await waitFor(() => expect(ingestButton()).toBeEnabled());
    fireEvent.change(screen.getByRole('combobox', { name: 'Timezone of F2_b.csv' }), {
      target: { value: 'Asia/Tokyo' },
    });
    fireEvent.click(ingestButton());

    await waitFor(() => expect(plans(api)).toHaveLength(1));
    expect(plans(api)[0].body.rows).toEqual([
      { source_file_id: fileId(0), timezone: 'Europe/Berlin', run_id: RUN },
      { source_file_id: fileId(1), timezone: 'Asia/Tokyo', new_run_name: 'F2' },
    ]);
  });

  it('offers the units of the batch study first and sends the tag of that study', async () => {
    api.on('get', STAGED_FILES, staged(['a.csv']));
    const study = experimentFixture({ id: STUDY, name: 'Feed screen', record_revision: '3' });
    api.on('get', '/api/experiments', { experiments: [study], total: 1, limit: 200, offset: 0 });
    api.on('get', '/api/experiments/{experiment_id}', study);
    api.on('get', UNITS, () => unitPage([plannedUnit(UNIT, 'Vessel B')], STUDY_TAG));
    await openBatch();
    const studies = await screen.findByRole('combobox', { name: 'Study' });
    await within(studies).findByRole('option', { name: 'Feed screen' });
    fireEvent.change(studies, { target: { value: STUDY } });
    fireEvent.change(destination('a.csv'), { target: { value: 'unit' } });

    const dialog = await screen.findByRole('dialog', { name: 'Planned unit for a.csv' });
    fireEvent.click(await within(dialog).findByRole('radio', { name: /^Vessel B/ }));
    const use = within(dialog).getByRole('button', { name: 'Use this unit' });
    await waitFor(() => expect(use).toBeEnabled());
    fireEvent.click(use);
    fireEvent.click(ingestButton());

    await waitFor(() => expect(plans(api)).toHaveLength(1));
    expect(plans(api)[0].body).toMatchObject({
      rows: [
        {
          source_file_id: fileId(0),
          timezone: null,
          destination: { experiment_id: STUDY, unit_id: UNIT },
        },
      ],
      experiment_etags: { [STUDY]: STUDY_TAG },
    });
  });

  /** Serves a two-vessel study found at `revision`, whose units are read at `unitsAt`. */
  function serveFeedScreen(revision: number, unitsAt = revision) {
    const study = experimentFixture({
      id: STUDY,
      name: 'Feed screen',
      record_revision: String(revision),
    });
    api.on('get', '/api/experiments', { experiments: [study], total: 1, limit: 200, offset: 0 });
    api.on('get', UNITS, () =>
      unitPage(
        [plannedUnit(UNIT, 'V1'), plannedUnit(fileId(80), 'V2')],
        `"experiment:${STUDY}:${unitsAt}"`
      )
    );
  }

  it.each([
    ['first', 'a.csv,V1,Feed screen', 'b.csv,V2,Feed screen'],
    ['last', 'b.csv,V2,Feed screen', 'a.csv,V1,Feed screen'],
  ])(
    'holds ingest while the %s row has an older revision of the same study',
    async (_, older, newer) => {
      api.on('get', STAGED_FILES, staged(['a.csv', 'b.csv']));
      serveFeedScreen(3);
      await openBatch();
      await fillCsv(older);
      await waitFor(() => expect(destination(older.slice(0, 5))).toHaveValue('unit'));
      serveFeedScreen(4);
      await fillCsv(newer);
      await waitFor(() => expect(destination(newer.slice(0, 5))).toHaveValue('unit'));

      const changed = 'This study changed between choices. Choose its units again.';
      expect(destination('a.csv')).toHaveAccessibleDescription(changed);
      expect(destination('b.csv')).toHaveAccessibleDescription(changed);
      expect(ingestButton()).toBeDisabled();
      expect(ingestButton()).toHaveAccessibleDescription('Fix the marked rows.');

      await fillCsv(older);
      await waitFor(() => expect(ingestButton()).toBeEnabled());
      fireEvent.click(ingestButton());
      await waitFor(() => expect(plans(api)).toHaveLength(1));
      expect(plans(api)[0].body.experiment_etags).toEqual({
        [STUDY]: `"experiment:${STUDY}:4"`,
      });
    }
  );

  it('fills nothing from a study that changes before its units are read', async () => {
    api.on('get', STAGED_FILES, staged(['a.csv']));
    serveFeedScreen(3, 4);
    await openBatch();
    await fillCsv('a.csv,V1,Feed screen');

    expect(
      await screen.findByText('A study changed while its units were read. Fill again.')
    ).toBeVisible();
    expect(destination('a.csv')).toHaveValue('none');
    expect(ingestButton()).toBeDisabled();
  });

  it('asks no timezone for elapsed times and sends none', async () => {
    api.on('get', STAGED_FILES, staged(['F2_b.csv']));
    await openBatch();
    await fillTemplate('{run}_{skip}.csv');
    await waitFor(() => expect(ingestButton()).toBeEnabled());
    expect(screen.queryByRole('combobox', { name: 'Timezone' })).toBeNull();
    fireEvent.click(ingestButton());

    await waitFor(() => expect(plans(api)).toHaveLength(1));
    expect(plans(api)[0].body.rows).toEqual([
      { source_file_id: fileId(0), timezone: null, new_run_name: 'F2' },
    ]);
  });
});

it('submits only the ingestible file when the page also has known and unknown duplicates', async () => {
  const page = staged(['future.csv', 'done.csv', 'new.csv'], ['done.csv']);
  Reflect.set(page.items[0], 'duplicate', 'reserved');

  api.on('get', STAGED_FILES, page);
  await openBatch();

  expect(
    await screen.findByText(
      'Skipped: The match is unclear. Check the data library before retrying.'
    )
  ).toBeVisible();
  expect(
    screen.getByText(
      'Skipped: This file was already imported. Check the data library for the original.'
    )
  ).toBeVisible();
  fireEvent.change(destination('new.csv'), { target: { value: 'new' } });
  fireEvent.click(ingestButton());

  await waitFor(() =>
    expect(plans(api)).toEqual([
      {
        body: {
          source_profile_revision_id: '33333333-3333-4333-8333-333333333333',
          rows: [
            {
              source_file_id: '11111111-1111-4111-8111-000000000002',
              timezone: null,
              new_run_name: 'new',
            },
          ],
          experiment_etags: {},
        },
        key: expect.any(String),
      },
    ])
  );
});

it('shows why the profile failed to load and loads it again on retry', async () => {
  api.on('get', PROFILE_ROUTE, inTurn(refusal(503, 'Profile unavailable'), profileRead()));
  api.on('get', STAGED_FILES, staged(['new.csv']));
  await openBatch();

  expect(await screen.findByText('Profile unavailable')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('combobox', { name: 'Destination of new.csv' })).toBeVisible();
});

it('shows why the staged files failed to load and loads them again on retry', async () => {
  const failure = () => refusal(503, 'Staged files unavailable');
  api.on('get', STAGED_FILES, inTurn<StagedSourceFilePage>(failure, failure, staged(['new.csv'])));
  await openBatch();

  expect(await screen.findByText('Staged files unavailable')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('combobox', { name: 'Destination of new.csv' })).toBeVisible();
});

it('shows a neutral state on a direct batch page with an unfamiliar revision state', async () => {
  const revision = approvedRevision(ELAPSED);
  Reflect.set(revision, 'state', 'reserved');

  api.on('get', REVISION_ROUTE, revision);
  api.on('get', STAGED_FILES, staged(['new.csv']));
  await openBatch();

  expect(await screen.findByText('Unknown revision state')).toBeVisible();
  expect(screen.queryByRole('button', { name: /^Ingest \d+ files?$/ })).toBeNull();
});
