import { beforeEach, describe, expect, it, vi } from 'vitest';
import { responseInputAPI } from '../response-input-discovery';
import {
  ResponseInputRunPageSchema,
  ResponseAcquisitionPageSchema,
  ResponseEventPageSchema,
  ResponsePhasePageSchema,
  SelectedMetricsReadSchema,
} from '@/lib/validation/response-input-discovery.schema';

const id = 'aaaaaaaa-1111-4222-8333-444444444444';
const study = { experiment_id: id, record_revision: '1', context_revision: '2' };
const run = {
  id,
  name: 'Run A',
  data_revision: '3',
  status: 'archived',
  membership: 'reference',
  reference_id: id,
  reference_label: 'Control',
};
const page = { total: 1000, limit: 1, offset: 0, selection_mode: 'explicit' };
const mockFetch = vi.fn();
beforeEach(() => {
  vi.stubGlobal('fetch', mockFetch);
  mockFetch.mockReset();
});

describe('response input metadata contract', () => {
  it('uses scoped no-store metadata routes and repeated selected UUIDs', async () => {
    mockFetch.mockResolvedValue(
      new Response(JSON.stringify({ ...page, study, runs: [run] }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );
    const controller = new AbortController();
    await responseInputAPI.runs(
      id,
      { ids: [id], include_references: true, include_archived: true },
      { signal: controller.signal }
    );
    const [url, config] = mockFetch.mock.calls[0];
    expect(String(url)).toContain(
      `/experiments/${id}/response-input-runs?ids=${id}&include_references=true&include_archived=true`
    );
    expect(config).toMatchObject({ cache: 'no-store', method: 'GET' });
    expect(config.signal).toBeInstanceOf(AbortSignal);
  });

  it('accepts closed metadata with revisions, source identity and absent event or phase times', () => {
    const context = { study, run };
    expect(ResponseInputRunPageSchema.parse({ ...page, study, runs: [run] }).total).toBe(1000);
    expect(
      ResponseAcquisitionPageSchema.safeParse({
        ...page,
        context,
        acquisitions: [
          {
            id,
            run_id: id,
            source_kind: 'assay',
            identity_status: 'legacy_proven',
            native_origin: { schema_version: 1, kind: 'sample_collection' },
            instrument_label: null,
            channel_label: null,
            technical_replicate_label: null,
          },
        ],
      }).success
    ).toBe(true);
    expect(
      ResponseEventPageSchema.safeParse({
        ...page,
        context,
        events: [{ id, event_type: 'Feed', event_ts_utc: null, time_source: 'unknown' }],
      }).success
    ).toBe(true);
    expect(
      ResponsePhasePageSchema.safeParse({
        ...page,
        context,
        phases: [
          {
            id,
            phase_type: 'Growth',
            start_event_id: id,
            end_event_id: null,
            start_ts_utc: null,
            end_ts_utc: null,
            start_time_hours: null,
            end_time_hours: null,
          },
        ],
      }).success
    ).toBe(true);
    expect(
      ResponseInputRunPageSchema.safeParse({ ...page, study, runs: [{ ...run, duration: 12 }] })
        .success
    ).toBe(false);
    expect(
      ResponseInputRunPageSchema.safeParse({
        ...page,
        study: { ...study, context_revision: 2 },
        runs: [run],
      }).success
    ).toBe(false);
  });

  it('resolves inactive metric UUIDs at the literal metric-types route with no approval inference', async () => {
    const metric = {
      id,
      code: 'selected',
      display_name: 'Saved metric',
      measurement_category: null,
      default_unit_id: null,
      method: null,
      basis: null,
      wavelength: null,
      assay_type: null,
      is_timeseries: false,
      is_active: false,
      is_reviewed: false,
      updated_at: '2026-09-05T00:00:00Z',
    };
    mockFetch.mockResolvedValue(
      new Response(JSON.stringify({ metrics: [metric], catalogue_epoch: '7' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );
    expect((await responseInputAPI.metrics([id])).metrics[0].is_active).toBe(false);
    expect(String(mockFetch.mock.calls[0][0])).toContain(`/metric-types/selected?ids=${id}`);
    expect(
      SelectedMetricsReadSchema.safeParse({
        metrics: [{ ...metric, approved: true }],
        catalogue_epoch: '7',
      }).success
    ).toBe(false);
  });
});

describe('reviewed rate metadata', () => {
  it('preserves absent choices and validates every supplied choice as closed', () => {
    const metric = {
      id,
      code: 'x',
      display_name: 'X',
      measurement_category: null,
      default_unit_id: null,
      method: null,
      basis: null,
      wavelength: null,
      assay_type: null,
      is_timeseries: true,
      is_active: true,
      is_reviewed: true,
      updated_at: '2026-09-19T00:00:00Z',
    };
    const legacy = { metrics: [metric], catalogue_epoch: '1' };
    expect(SelectedMetricsReadSchema.parse(legacy)).toEqual(legacy);
    const choice = {
      approval: {
        fit: 'log_linear',
        input_basis: { unit_id: null, dimensionless: true },
        output_unit_id: id,
        rationale: 'Reviewed.',
      },
      relation: { output_unit_id: id, numerator_unit_id: null },
    };
    const current = { ...legacy, metrics: [{ ...metric, rate_choices: [choice] }] };
    expect(SelectedMetricsReadSchema.parse(current)).toEqual(current);
    expect(
      SelectedMetricsReadSchema.safeParse({
        ...legacy,
        metrics: [{ ...metric, rate_choices: [{ ...choice, guessed: true }] }],
      }).success
    ).toBe(false);
  });
});
