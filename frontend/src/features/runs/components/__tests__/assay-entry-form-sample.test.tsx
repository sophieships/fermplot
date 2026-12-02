import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { makeSample } from '@/__tests__/fixtures/run';
import { jsonResponse } from '@/__tests__/json-response';
import { APIError } from '@/lib/api/errors';
import { AssayEntryForm } from '../assay-entry-form';

vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({
      metricsAPI: { list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>
);

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace' }),
}));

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
      samplesAPI: { create: vi.fn() },
      assayResultsAPI: { create: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/samples')>
);

import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { commandReceipt } from '@/__tests__/command-receipt';
import { assayResultsAPI, samplesAPI } from '@/lib/api/endpoints/samples';
import {
  expectAssayPosted,
  fillRequiredFields,
  RUN_ID,
  render,
  SAMPLE_ID,
  save,
  serveCommands,
  stubPointerCapture,
} from './assay-entry-form-fixtures';

beforeAll(stubPointerCapture);

afterEach(() => vi.unstubAllGlobals());

describe('AssayEntryForm samples', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    serveCommands();
  });

  it('creates a sample then posts the assay result and refreshes', async () => {
    const onCreated = vi.fn();
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={onCreated} />);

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
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />);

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
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[existing]} onCreated={vi.fn()} />);

    await fillRequiredFields();
    await userEvent.type(screen.getByLabelText('Sample volume (mL, optional)'), '5');
    await save();

    expect(
      await screen.findByText(
        'This sample already exists; its volume is recorded only when it is created.'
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
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />);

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
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[existing]} onCreated={vi.fn()} />);

    await fillRequiredFields();
    await save();

    await waitFor(() => expect(assayResultsAPI.create).toHaveBeenCalledTimes(1));
    expect(samplesAPI.create).not.toHaveBeenCalled();
    expectAssayPosted(expect.any(Object));
  });

  it('keeps a created sample when its assay is refused and retries without recreating it', async () => {
    vi.mocked(assayResultsAPI.create).mockRejectedValueOnce(
      new APIError(422, 'Unprocessable Entity', {
        detail: { code: 'assay_unit_incompatible', message: 'Unit RPM is not a concentration' },
      })
    );
    const onCreated = vi.fn();
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={onCreated} />);

    await fillRequiredFields();
    await save();
    expect(await screen.findByText('Unit RPM is not a concentration')).toBeInTheDocument();
    expect(onCreated).not.toHaveBeenCalled();

    await save();

    await waitFor(() => expect(assayResultsAPI.create).toHaveBeenCalledTimes(2));
    expect(samplesAPI.create).toHaveBeenCalledTimes(1);
    expectAssayPosted(expect.any(Object));
    expect(await screen.findByText('Assay result saved.')).toBeInTheDocument();
    expect(onCreated).toHaveBeenCalledWith('9');
  });
});
