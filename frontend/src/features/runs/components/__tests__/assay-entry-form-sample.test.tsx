import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import { type ApiFetchStub, deferredReply, inTurn, refusal } from '@/__tests__/fetch-stub';
import { makeAssay, makeSample } from '@/__tests__/fixtures/run';
import { renderApp } from '@/__tests__/test-app';
import type { SampleReceipt } from '@/lib/api/endpoints/samples';
import { AssayCorrectionDialog } from '../assay-correction-dialog';
import {
  assayPosted,
  assayReceipt,
  chooseAnalyte,
  chooseUnit,
  fillRequiredFields,
  openAnalytes,
  pinReaderZone,
  RESULT_CORRECTIONS,
  RESULTS,
  RUN_ID,
  renderAssays,
  renderForm,
  resultPage,
  SAMPLE_ID,
  SAMPLE_RESULTS,
  SAMPLES,
  samplePage,
  save,
  serveCommands,
} from './assay-entry-form-fixtures';

const SAMPLE_CORRECTIONS = '/api/samples/{sample_id}/corrections';
const RESULT_ID = 'dddddddd-dddd-dddd-dddd-dddddddddddd';
const sample = makeSample({ id: SAMPLE_ID, run_id: RUN_ID, sample_code: 'S-001' });
const glucosePosted = {
  measurement_type_code: 'glucose',
  unit_symbol: 'g/L',
  value_numeric: 4.2,
  quality: 'good',
};
const newSample = {
  sample_code: 'S-001',
  sample_time_hours: 24,
  time_source: 'manual',
  source_type: 'manual',
};

pinReaderZone();

let api: ApiFetchStub;
beforeEach(() => {
  api = serveCommands();
});

const samplesPosted = () => api.requestsTo('post', SAMPLES);
const assaysPosted = () => api.requestsTo('post', SAMPLE_RESULTS);
const enterVolume = (volume: string) =>
  userEvent.type(screen.getByLabelText('Sample volume (mL, optional)'), volume);

const replaceIn = async (label: string, text: string) => {
  await userEvent.clear(screen.getByLabelText(label));
  await userEvent.type(screen.getByLabelText(label), text);
};
const duplicate = () =>
  refusal(409, {
    code: 'assay_result_exists',
    message: 'An assay result already exists for this sample, analyte, and method.',
    existing_result_id: RESULT_ID,
  });

describe('a duplicate refusal', () => {
  it('opens Correct for the result it names', async () => {
    const assay = makeAssay({
      id: RESULT_ID,
      run_id: RUN_ID,
      sample_id: SAMPLE_ID,
      unit_symbol: 'g/L',
      value_numeric: 3.3,
    });
    const listed = inTurn(
      resultPage([]),
      resultPage([{ ...assay, id: 'another-result' }], { total: 2 })
    );
    api.on('get', SAMPLES, samplePage([sample]));
    api.on('get', RESULTS, (request) =>
      request.query.get('result_id') === RESULT_ID ? resultPage([assay]) : listed(request)
    );
    api.on('post', SAMPLE_RESULTS, duplicate());
    api.on('get', RESULT_CORRECTIONS, { observation_id: RESULT_ID, corrections: [] });
    api.on(
      'post',
      RESULT_CORRECTIONS,
      commandReceipt('assay_result.correct', 'assay_result', RESULT_ID, '4')
    );
    const { onAssaysChanged } = await renderAssays('scientist');

    await screen.findByLabelText('Sample code');
    await fillRequiredFields();
    await save();

    expect(await screen.findByText(/An assay result already exists/)).toBeVisible();
    await userEvent.click(await screen.findByRole('button', { name: /^Correct$/ }));
    const dialog = within(screen.getByRole('dialog', { name: 'Correct result' }));
    const value = dialog.getByLabelText('Reported value (g/L)');
    expect(value).toHaveValue(3.3);
    await userEvent.clear(value);
    await userEvent.type(value, '4.2');
    await userEvent.type(dialog.getByLabelText('Reason'), 'Checked instrument output');
    await userEvent.click(dialog.getByRole('button', { name: 'Save correction' }));

    await waitFor(() => expect(onAssaysChanged).toHaveBeenCalledWith('4'));
    const { pathParams, body, headers } = api.lastRequest('post', RESULT_CORRECTIONS);
    expect(headers.get('Idempotency-Key')).toMatch(/^ui-/);
    expect(pathParams.result_id).toBe(RESULT_ID);
    expect(body).toEqual({ value_numeric: 4.2, reason: 'Checked instrument output' });
    expect(assaysPosted()).toHaveLength(1);
  });

  it('posts a repeat for the same sample on request', async () => {
    api.on('get', RESULTS, resultPage([makeAssay({ id: RESULT_ID })]));
    api.on('post', SAMPLE_RESULTS, inTurn(duplicate(), assayReceipt('9')));
    const onCreated = await renderForm({ existingSamples: [sample] }, 'scientist');

    await fillRequiredFields();
    await save();
    await userEvent.click(await screen.findByRole('button', { name: 'Add a repeat' }));

    await waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(samplesPosted()).toHaveLength(0);
    expect(assayPosted(api)).toEqual([SAMPLE_ID, { ...glucosePosted, add_repeat: true }]);
  });
});

describe('the sample of a new result', () => {
  it('is created before the assay result is posted', async () => {
    const onCreated = await renderForm();

    await fillRequiredFields();
    await save();

    await waitFor(() => expect(onCreated).toHaveBeenCalledWith('9'));
    const [created] = samplesPosted();
    expect(created.pathParams.run_id).toBe(RUN_ID);
    expect(created.body).toEqual(newSample);
    expect(assayPosted(api)).toEqual([SAMPLE_ID, glucosePosted]);
    const [sampleKey, assayKey] = [created, assaysPosted()[0]].map(({ headers }) =>
      headers.get('Idempotency-Key')
    );
    expect(sampleKey).toBeTruthy();
    expect(assayKey).toBeTruthy();
    expect(sampleKey).not.toBe(assayKey);
  });

  it('is reused when its code exists, and then takes no volume', async () => {
    await renderForm({ existingSamples: [sample] });

    await fillRequiredFields();
    await enterVolume('5');
    await save();
    expect(
      await screen.findByText(
        "Use Correct sample to change an existing sample's withdrawal volume."
      )
    ).toBeInTheDocument();
    expect(assaysPosted()).toHaveLength(0);

    await userEvent.clear(screen.getByLabelText('Sample volume (mL, optional)'));
    await save();
    expect(await screen.findByText('Assay result saved.')).toBeVisible();
    expect(samplesPosted()).toHaveLength(0);
    expect(assayPosted(api)).toEqual([SAMPLE_ID, glucosePosted]);
  });

  it('is not confirmed by a receipt of another kind, and is retried with the same key', async () => {
    api.on(
      'post',
      SAMPLES,
      inTurn<SampleReceipt>(
        commandReceipt('sample.create', 'run', RUN_ID),
        commandReceipt('sample.create', 'sample', SAMPLE_ID, '8')
      )
    );
    await renderForm();

    await fillRequiredFields();
    await save();
    expect(
      await screen.findByText(
        'The result could not be confirmed. Retry to recover the same command; it will not be applied twice.'
      )
    ).toBeInTheDocument();
    expect(assaysPosted()).toHaveLength(0);

    await save();
    expect(await screen.findByText('Assay result saved.')).toBeInTheDocument();
    const keys = samplesPosted().map(({ headers }) => headers.get('Idempotency-Key'));
    expect(keys).toHaveLength(2);
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
  });

  it('is created once with its volume, across a refused assay and a second analyte', async () => {
    const incompatible = {
      code: 'assay_unit_incompatible',
      message: 'Unit RPM is not a concentration',
    };
    api.on('post', SAMPLE_RESULTS, inTurn(refusal(422, incompatible), assayReceipt('9')));
    const onCreated = await renderForm();

    await fillRequiredFields();
    await enterVolume('5.5');
    await save();
    expect(await screen.findByText('Unit RPM is not a concentration')).toBeInTheDocument();
    expect(onCreated).not.toHaveBeenCalled();

    await save();
    expect(await screen.findByText('Assay result saved.')).toBeVisible();
    expect(onCreated).toHaveBeenCalledWith('9');
    expect(assayPosted(api)).toEqual([SAMPLE_ID, glucosePosted]);

    await openAnalytes();
    await chooseAnalyte('Dissolved Oxygen');
    await chooseUnit('%');
    await userEvent.type(screen.getByLabelText('Value'), '41');
    await save();
    await waitFor(() => expect(assaysPosted()).toHaveLength(3));
    expect(await screen.findByText('Assay result saved.')).toBeVisible();
    expect(assayPosted(api)).toEqual([
      SAMPLE_ID,
      { measurement_type_code: 'do_percent', unit_symbol: '%', value_numeric: 41, quality: 'good' },
    ]);
    expect(samplesPosted().map(({ body }) => body)).toEqual([{ ...newSample, volume_ml: 5.5 }]);
  });
});

describe('the collection time of an existing sample', () => {
  const lockedTime = () => screen.getByLabelText('Existing sample time');

  it('replaces a conflicting typed time before the assay is attached', async () => {
    await renderForm({ existingSamples: [{ ...sample, sample_time_hours: 6 }] });

    await userEvent.type(screen.getByLabelText('Sample time (h)'), '24');
    await fillRequiredFields();

    expect(lockedTime()).toHaveValue('6 h');
    expect(lockedTime()).toHaveAttribute('readonly');
    await save();
    expect(await screen.findByText('Assay result saved.')).toBeVisible();
    expect(samplesPosted()).toHaveLength(0);
    expect(assayPosted(api)).toEqual([SAMPLE_ID, glucosePosted]);
  });

  it('gives the typed time back when the code names a new sample', async () => {
    await renderForm({ existingSamples: [{ ...sample, sample_time_hours: 6 }] });

    await userEvent.type(screen.getByLabelText('Sample time (h)'), '24');
    await fillRequiredFields();
    await userEvent.type(screen.getByLabelText('Sample code'), '-B');
    expect(screen.getByLabelText('Sample time (h)')).toHaveValue(24);
    await save();

    expect(await screen.findByText('Assay result saved.')).toBeVisible();
    expect(samplesPosted().map(({ body }) => body)).toEqual([
      { ...newSample, sample_code: 'S-001-B' },
    ]);
  });

  it.each([
    ['its timestamp', '2026-03-08T12:00:00Z', /^8 Mar 2026, 08:00/],
    ['a dash', null, /^--$/],
  ])('without hours is %s, and does not block the assay', async (_, sample_ts_utc, shown) => {
    await renderForm({
      existingSamples: [{ ...sample, sample_time_hours: null, sample_ts_utc }],
    });

    await fillRequiredFields();
    expect((lockedTime() as HTMLInputElement).value).toMatch(shown);
    await save();

    expect(await screen.findByText('Assay result saved.')).toBeVisible();
    expect(assayPosted(api)).toEqual([SAMPLE_ID, glucosePosted]);
  });

  it('is locked once the sample is created, even when its assay is refused', async () => {
    api.on(
      'post',
      SAMPLE_RESULTS,
      refusal(422, { code: 'assay_unit_incompatible', message: 'Unit RPM is not a concentration' })
    );
    await renderForm();

    await fillRequiredFields();
    await save();

    expect(await screen.findByText('Unit RPM is not a concentration')).toBeVisible();
    expect(lockedTime()).toHaveValue('24 h');
  });
});

describe('a response that arrives after the entry was edited', () => {
  it('keeps the newer value and note, and names the result it saved', async () => {
    const response = deferredReply<SampleReceipt>();
    api.on('post', SAMPLE_RESULTS, () => response.promise);
    const onCreated = await renderForm({ existingSamples: [sample] });

    await fillRequiredFields();
    await save();
    await waitFor(() => expect(assaysPosted()).toHaveLength(1));
    await replaceIn('Sample code', 'S-002');
    await replaceIn('Value', '7.7');
    await userEvent.type(screen.getByLabelText('Deviation note (optional)'), 'late draw');
    response.resolve(assayReceipt('9'));

    await waitFor(() => expect(onCreated).toHaveBeenCalledWith('9'));
    expect(assayPosted(api)).toEqual([SAMPLE_ID, glucosePosted]);
    expect(screen.getByLabelText('Value')).toHaveValue(7.7);
    expect(screen.getByLabelText('Deviation note (optional)')).toHaveValue('late draw');
    expect(screen.getByText('Glucose result for S-001 saved.')).toBeVisible();
  });

  it('keeps the volume entered for another sample', async () => {
    const response = deferredReply<SampleReceipt>();
    api.on('post', SAMPLES, () => response.promise);
    const onCreated = await renderForm();

    await fillRequiredFields();
    await enterVolume('5');
    await save();
    await waitFor(() => expect(samplesPosted()).toHaveLength(1));
    await replaceIn('Sample code', 'S-002');
    response.resolve(commandReceipt('sample.create', 'sample', SAMPLE_ID, '8'));

    await waitFor(() => expect(onCreated).toHaveBeenCalledWith('9'));
    expect(screen.getByLabelText('Sample volume (mL, optional)')).toHaveValue(5);
    expect(screen.getByLabelText('Value')).toHaveValue(4.2);
  });

  it('does not offer a repeat of a refused duplicate for another sample', async () => {
    const response = deferredReply<SampleReceipt>();
    api.on('post', SAMPLE_RESULTS, () => response.promise);
    await renderForm({ existingSamples: [sample] });

    await fillRequiredFields();
    await save();
    await waitFor(() => expect(assaysPosted()).toHaveLength(1));
    await replaceIn('Sample code', 'S-002');
    response.resolve(duplicate());

    expect(await screen.findByText(/An assay result already exists/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Add a repeat' })).not.toBeInTheDocument();
  });
});

describe('AssayCorrectionDialog', () => {
  it('corrects an existing result and shows its prior reported value', async () => {
    const result = makeAssay({ id: 'r1', unit_symbol: 'g/L', value_numeric: 4.2 });
    const changed = vi.fn();
    api.on('get', RESULT_CORRECTIONS, {
      observation_id: 'r1',
      corrections: [
        {
          actor: 'Alex',
          actor_principal_id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',
          reason: 'Reviewed instrument output',
          corrected_at: '2025-02-19T20:00:00Z',
          data_revision: '3',
          before: { value_numeric: 4.1 },
          after: { value_numeric: 4.2 },
        },
      ],
    });
    api.on(
      'post',
      RESULT_CORRECTIONS,
      commandReceipt('assay_result.correct', 'assay_result', 'r1', '4')
    );
    await renderApp(
      <AssayCorrectionDialog
        runId={result.run_id}
        target={{ result, sampleCode: 'S-2' }}
        canCorrect
        onCorrected={changed}
      />
    );

    await userEvent.click(screen.getByRole('button', { name: 'Correct result' }));
    const dialog = within(screen.getByRole('dialog'));
    expect(await dialog.findByText('Reviewed instrument output')).toBeInTheDocument();
    expect(dialog.getByText('4.1 → 4.2')).toBeInTheDocument();
    const value = dialog.getByLabelText('Reported value (g/L)');
    await userEvent.clear(value);
    await userEvent.type(value, '4.3');
    await userEvent.type(dialog.getByLabelText('Reason'), 'Checked dilution');
    await userEvent.click(dialog.getByRole('button', { name: 'Save correction' }));

    await waitFor(() => expect(changed).toHaveBeenCalledWith('4'));
    const { pathParams, body, headers } = api.lastRequest('post', RESULT_CORRECTIONS);
    expect(headers.get('Idempotency-Key')).toMatch(/^ui-/);
    expect(pathParams.result_id).toBe('r1');
    expect(body).toEqual({ value_numeric: 4.3, reason: 'Checked dilution' });
    expect(samplesPosted()).toHaveLength(0);
    expect(assaysPosted()).toHaveLength(0);
  });

  it('corrects the withdrawal and offset-bearing timestamp for a selected sample', async () => {
    const withdrawn = makeSample({ id: 's2', sample_code: 'S-2', volume_ml: 20 });
    const changed = vi.fn();
    api.on('get', SAMPLE_CORRECTIONS, { observation_id: 's2', corrections: [] });
    api.on('post', SAMPLE_CORRECTIONS, commandReceipt('sample.correct', 'sample', 's2', '5'));
    await renderApp(
      <AssayCorrectionDialog
        runId={withdrawn.run_id}
        dataRevision="4"
        target={{ samples: [withdrawn] }}
        canCorrect
        onCorrected={changed}
      />
    );
    await userEvent.click(screen.getByRole('button', { name: 'Correct sample' }));
    const dialog = within(screen.getByRole('dialog'));
    await userEvent.click(dialog.getByRole('combobox', { name: 'Sample' }));
    await userEvent.click(await screen.findByRole('option', { name: 'S-2' }));
    await userEvent.type(dialog.getByLabelText('Withdrawal volume (mL)'), '25');
    await userEvent.selectOptions(dialog.getByLabelText('Withdrawal kind'), 'partial_harvest');
    const timestamp = dialog.getByLabelText('Collection timestamp (ISO 8601 with offset)');
    await userEvent.type(timestamp, '2026-03-08T04:00:00');
    await userEvent.type(dialog.getByLabelText('Reason'), 'Checked collection log');
    await userEvent.click(dialog.getByRole('button', { name: 'Save correction' }));
    expect(
      await dialog.findByText(/enter an ISO 8601 timestamp with a UTC offset/i)
    ).toBeInTheDocument();
    expect(api.requestsTo('post', SAMPLE_CORRECTIONS)).toHaveLength(0);

    await userEvent.type(timestamp, '-08:00');
    await userEvent.click(dialog.getByRole('button', { name: 'Save correction' }));

    await waitFor(() => expect(changed).toHaveBeenCalledWith('5'));
    const { pathParams, body, headers } = api.lastRequest('post', SAMPLE_CORRECTIONS);
    expect(pathParams.sample_id).toBe('s2');
    expect(headers.get('If-Match')).toBe(`"run:${withdrawn.run_id}:4"`);
    expect(headers.get('Idempotency-Key')).toMatch(/^ui-/);
    expect(body).toEqual({
      sample_ts_utc: '2026-03-08T04:00:00-08:00',
      volume_ml: 25,
      withdrawal_kind: 'partial_harvest',
      reason: 'Checked collection log',
    });
    expect(samplesPosted()).toHaveLength(0);
    expect(assaysPosted()).toHaveLength(0);
  });
});
