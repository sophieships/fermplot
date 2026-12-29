import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { makeAssay, makeSample } from '@/__tests__/fixtures/run';
import { jsonResponse } from '@/__tests__/json-response';
import { APIError } from '@/lib/api/errors';
import { AssayEntryForm } from '../assay-entry-form';
import { AssaysTab } from '../assays-tab';

vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({
      metricsAPI: { list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>
);

const signedInAs = { role: 'scientist' } as const;

vi.mock(
  '@/lib/api/endpoints/units',
  () =>
    ({
      unitsAPI: { list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/units')>
);

vi.mock(
  '@/lib/api/endpoints/samples',
  () =>
    ({
      samplesAPI: { create: vi.fn(), listAllRun: vi.fn() },
      assayResultsAPI: {
        create: vi.fn(),
        listAllRun: vi.fn(),
        listRun: vi.fn(),
        corrections: vi.fn(),
        correct: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/samples')>
);

import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { commandReceipt } from '@/__tests__/command-receipt';
import { assayResultsAPI, samplesAPI } from '@/lib/api/endpoints/samples';
import {
  chooseAnalyte,
  chooseUnit,
  expectAssayPosted,
  fillRequiredFields,
  openAnalytes,
  RUN_ID,
  render,
  SAMPLE_ID,
  save,
  serveCommands,
} from './assay-entry-form-fixtures';

afterEach(() => vi.unstubAllGlobals());

describe('AssayEntryForm samples', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    serveCommands();
  });

  it('opens Correct for the result named by a duplicate refusal', async () => {
    const existingId = 'dddddddd-dddd-dddd-dddd-dddddddddddd';
    const sample = makeSample({ id: SAMPLE_ID, run_id: RUN_ID, sample_code: 'S-001' });
    const assay = makeAssay({
      id: existingId,
      run_id: RUN_ID,
      sample_id: SAMPLE_ID,
      unit_symbol: 'g/L',
      value_numeric: 3.3,
    });
    vi.mocked(samplesAPI.listAllRun).mockResolvedValue({
      items: [sample],
      total: 1,
      truncated: false,
    });
    vi.mocked(assayResultsAPI.listAllRun)
      .mockResolvedValueOnce({ items: [], total: 0, truncated: false })
      .mockResolvedValue({
        items: [{ ...assay, id: 'another-result' }],
        total: 2,
        truncated: true,
      });
    vi.mocked(assayResultsAPI.create).mockRejectedValueOnce(
      new APIError(409, 'Conflict', {
        detail: {
          code: 'assay_result_exists',
          message: 'An assay result already exists for this sample, analyte, and method.',
          existing_result_id: existingId,
        },
      })
    );
    vi.mocked(assayResultsAPI.listRun).mockResolvedValue({
      assay_results: [assay],
      total: 1,
      limit: 1,
      offset: 0,
      has_more: false,
      next_cursor: null,
    });
    vi.mocked(assayResultsAPI.corrections).mockResolvedValue({
      observation_id: existingId,
      corrections: [],
    });
    vi.mocked(assayResultsAPI.correct).mockResolvedValue(
      commandReceipt('assay_result.correct', 'assay_result', existingId, '4')
    );
    const onAssaysChanged = vi.fn();
    render(<AssaysTab runId={RUN_ID} onAssaysChanged={onAssaysChanged} />, signedInAs);

    await screen.findByLabelText('Sample code');
    await fillRequiredFields();
    await save();

    expect(await screen.findByText(/An assay result already exists/)).toBeVisible();
    await userEvent.click(await screen.findByRole('button', { name: /^Correct$/ }));
    const dialog = screen.getByRole('dialog', { name: 'Correct result' });
    const value = within(dialog).getByLabelText('Reported value (g/L)');
    expect(value).toHaveValue(3.3);
    await userEvent.clear(value);
    await userEvent.type(value, '4.2');
    await userEvent.type(within(dialog).getByLabelText('Reason'), 'Checked instrument output');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save correction' }));

    await waitFor(() => expect(onAssaysChanged).toHaveBeenCalledWith('4'));
    expect(assayResultsAPI.correct).toHaveBeenCalledWith(
      existingId,
      { value_numeric: 4.2, reason: 'Checked instrument output' },
      expect.any(String)
    );
    expect(assayResultsAPI.create).toHaveBeenCalledTimes(1);
  });

  it('posts a repeat for the same sample after a duplicate refusal', async () => {
    const resultId = 'dddddddd-dddd-dddd-dddd-dddddddddddd';
    const sample = makeSample({ id: SAMPLE_ID, run_id: RUN_ID, sample_code: 'S-001' });
    vi.mocked(assayResultsAPI.create).mockRejectedValueOnce(
      new APIError(409, 'Conflict', {
        detail: { code: 'assay_result_exists', existing_result_id: resultId },
      })
    );
    const onCreated = vi.fn();
    render(
      <AssayEntryForm runId={RUN_ID} existingSamples={[sample]} onCreated={onCreated} />,
      signedInAs
    );

    await fillRequiredFields();
    await save();
    await userEvent.click(await screen.findByRole('button', { name: 'Add a repeat' }));

    await waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(samplesAPI.create).not.toHaveBeenCalled();
    expect(assayResultsAPI.create).toHaveBeenLastCalledWith(
      SAMPLE_ID,
      expect.objectContaining({ add_repeat: true, measurement_type_code: 'glucose' }),
      expect.any(String)
    );
  });

  it('creates a sample then posts the assay result and refreshes', async () => {
    const onCreated = vi.fn();
    render(
      <AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={onCreated} />,
      signedInAs
    );

    await fillRequiredFields();
    await save();

    await waitFor(() => expect(assayResultsAPI.create).toHaveBeenCalledTimes(1));
    expect(samplesAPI.create).toHaveBeenCalledWith(
      RUN_ID,
      {
        sample_code: 'S-001',
        sample_time_hours: 24,
        time_source: 'manual',
        source_type: 'manual',
      },
      expect.any(String)
    );
    expectAssayPosted({
      measurement_type_code: 'glucose',
      unit_symbol: 'g/L',
      value_numeric: 4.2,
      quality: 'good',
    });
    const [, , sampleKey] = vi.mocked(samplesAPI.create).mock.calls[0];
    const [, , assayKey] = vi.mocked(assayResultsAPI.create).mock.calls[0];
    expect(sampleKey).not.toBe(assayKey);
    expect(onCreated).toHaveBeenCalledWith('9');
  });

  it('records the sample volume when it creates the sample', async () => {
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />, signedInAs);

    await fillRequiredFields();
    await userEvent.type(screen.getByLabelText('Sample volume (mL, optional)'), '5.5');
    await save();

    await waitFor(() => expect(assayResultsAPI.create).toHaveBeenCalledTimes(1));
    expect(samplesAPI.create).toHaveBeenCalledWith(
      RUN_ID,
      {
        sample_code: 'S-001',
        sample_time_hours: 24,
        time_source: 'manual',
        source_type: 'manual',
        volume_ml: 5.5,
      },
      expect.any(String)
    );
  });

  it('refuses a volume for a sample that already exists', async () => {
    const existing = makeSample({ id: SAMPLE_ID, run_id: RUN_ID, sample_code: 'S-001' });
    render(
      <AssayEntryForm runId={RUN_ID} existingSamples={[existing]} onCreated={vi.fn()} />,
      signedInAs
    );

    await fillRequiredFields();
    await userEvent.type(screen.getByLabelText('Sample volume (mL, optional)'), '5');
    await save();

    expect(
      await screen.findByText(
        "Use Correct sample to change an existing sample's withdrawal volume."
      )
    ).toBeInTheDocument();
    expect(assayResultsAPI.create).not.toHaveBeenCalled();
  });

  it('rejects an unexpected sample receipt kind and reuses the key on retry', async () => {
    const { samplesAPI: actualSamples } = await vi.importActual<
      typeof import('@/lib/api/endpoints/samples')
    >('@/lib/api/endpoints/samples');
    vi.mocked(samplesAPI.create)
      .mockImplementationOnce(actualSamples.create)
      .mockImplementationOnce(actualSamples.create);
    const fetch = vi
      .fn<typeof globalThis.fetch>()
      .mockResolvedValueOnce(jsonResponse(commandReceipt('sample.create', 'run', RUN_ID)))
      .mockResolvedValueOnce(
        jsonResponse(commandReceipt('sample.create', 'sample', SAMPLE_ID, '8'))
      );
    vi.stubGlobal('fetch', fetch);
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />, signedInAs);

    await fillRequiredFields();
    await save();

    expect(
      await screen.findByText(
        'The result could not be confirmed. Retry to recover the same command; it will not be applied twice.'
      )
    ).toBeInTheDocument();
    expect(assayResultsAPI.create).not.toHaveBeenCalled();

    await save();

    expect(await screen.findByText('Assay result saved.')).toBeInTheDocument();
    const keys = fetch.mock.calls.map(([, init]) =>
      new Headers(init?.headers).get('Idempotency-Key')
    );
    expect(keys[0]).toEqual(expect.any(String));
    expect(keys[1]).toBe(keys[0]);
  });

  it('reuses an existing sample with the same code instead of creating one', async () => {
    const existing = makeSample({
      id: SAMPLE_ID,
      run_id: RUN_ID,
      sample_code: 'S-001',
      sample_time_hours: 24,
      time_source: 'manual',
      created_at: '2026-06-01T00:00:00Z',
      updated_at: '2026-06-01T00:00:00Z',
    });
    render(
      <AssayEntryForm runId={RUN_ID} existingSamples={[existing]} onCreated={vi.fn()} />,
      signedInAs
    );

    await fillRequiredFields();
    await save();

    await waitFor(() => expect(assayResultsAPI.create).toHaveBeenCalledTimes(1));
    expect(samplesAPI.create).not.toHaveBeenCalled();
    expectAssayPosted(expect.any(Object));
  });

  it('retries a refused assay after creating its sample with a volume', async () => {
    vi.mocked(assayResultsAPI.create).mockRejectedValueOnce(
      new APIError(422, 'Unprocessable Entity', {
        detail: { code: 'assay_unit_incompatible', message: 'Unit RPM is not a concentration' },
      })
    );
    const onCreated = vi.fn();
    render(
      <AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={onCreated} />,
      signedInAs
    );

    await fillRequiredFields();
    await userEvent.type(screen.getByLabelText('Sample volume (mL, optional)'), '5.5');
    await save();
    expect(await screen.findByText('Unit RPM is not a concentration')).toBeInTheDocument();
    expect(onCreated).not.toHaveBeenCalled();

    await save();

    expect(await screen.findByText('Assay result saved.')).toBeVisible();
    await waitFor(() => expect(assayResultsAPI.create).toHaveBeenCalledTimes(2));
    expect(samplesAPI.create).toHaveBeenCalledTimes(1);
    expectAssayPosted(expect.any(Object));
    expect(onCreated).toHaveBeenCalledWith('9');
  });

  it('saves a second analyte after creating its sample with a volume', async () => {
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />, signedInAs);

    await fillRequiredFields();
    await userEvent.type(screen.getByLabelText('Sample volume (mL, optional)'), '5.5');
    await save();
    expect(await screen.findByText('Assay result saved.')).toBeVisible();

    await openAnalytes();
    await chooseAnalyte('Dissolved Oxygen');
    await chooseUnit('%');
    await userEvent.type(screen.getByLabelText('Value'), '41');
    await save();

    expect(await screen.findByText('Assay result saved.')).toBeVisible();
    expect(samplesAPI.create).toHaveBeenCalledTimes(1);
    expectAssayPosted({
      measurement_type_code: 'do_percent',
      unit_symbol: '%',
      value_numeric: 41,
      quality: 'good',
    });
  });
});
