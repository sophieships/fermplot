import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { type ApiFetchStub, refusal } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import {
  approvedRevision,
  CLOCK,
  fileId,
  fillTemplate,
  ingestButton,
  PROFILE,
  plannedUnit,
  RUN,
  staged,
  UNITS,
  unitPage,
} from './batch-fixtures';
import {
  openBatch,
  PLAN,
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
    expect(screen.getByText('Skipped: Already ingested')).toBeVisible();
    expect(screen.queryByRole('combobox', { name: 'Destination of done.csv' })).toBeNull();
    expect(ingestButton()).toBeDisabled();
    expect(ingestButton()).toHaveAccessibleDescription('2 files need a destination.');
    expect(window.localStorage.setItem).toHaveBeenCalledWith(
      expect.stringContaining(`batch-template.${PROFILE}`),
      '{run}_{skip}.csv'
    );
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
    expect(destination('F2_b.csv')).toHaveAccessibleDescription('A run already has this name.');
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
});
