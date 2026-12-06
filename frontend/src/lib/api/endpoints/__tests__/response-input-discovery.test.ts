import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import type { components } from '../../generated/openapi';
import { responseInputAPI } from '../response-input-discovery';

type Schemas = components['schemas'];
const id = 'aaaaaaaa-1111-4222-8333-444444444444';
const second = 'bbbbbbbb-1111-4222-8333-444444444444';
const study = { experiment_id: id, record_revision: '1', context_revision: '2' };
const run: Schemas['ResponseInputRun'] = {
  id,
  name: 'Run A',
  data_revision: '3',
  status: 'archived',
  membership: 'reference',
  reference_id: id,
  reference_label: 'Control',
};
const page = { total: 1000, limit: 1, offset: 0, selection_mode: 'explicit' as const };
const metric: Schemas['SelectedMetric'] = {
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
const mockFetch = vi.fn();
beforeEach(() => {
  vi.stubGlobal('fetch', mockFetch);
  mockFetch.mockReset();
});

describe('response input metadata contract', () => {
  it('uses scoped no-store metadata routes and repeated selected UUIDs', async () => {
    const result: Schemas['ResponseInputRunPage'] = { ...page, study, runs: [run] };
    mockFetch.mockResolvedValue(jsonResponse(result));
    const controller = new AbortController();
    const runs = await responseInputAPI.runs(
      id,
      { ids: [id], include_references: true, include_archived: true },
      { signal: controller.signal, workspaceId: 'workspace-1' }
    );
    const [url, config] = mockFetch.mock.calls[0];
    expect(String(url)).toContain(
      '/experiments/aaaaaaaa-1111-4222-8333-444444444444/response-input-runs?ids=aaaaaaaa-1111-4222-8333-444444444444&include_references=true&include_archived=true'
    );
    expect(config).toMatchObject({ cache: 'no-store', method: 'GET' });
    expect(config.signal).toBeInstanceOf(AbortSignal);
    expect(new Headers(config.headers).get('X-Workspace-ID')).toBe('workspace-1');
    expect(runs.total).toBe(1000);
    expect(runs.study.context_revision).toBe('2');
    expect(runs.runs[0].reference_label).toBe('Control');
  });

  it('reads source identity and absent event or phase times', async () => {
    const context = { study, run };
    const acquisitions: Schemas['ResponseAcquisitionPage'] = {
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
    };
    const events: Schemas['ResponseEventPage'] = {
      ...page,
      context,
      events: [
        {
          id,
          event_type: 'Feed',
          event_kind: 'feed_start',
          event_ts_utc: null,
          time_source: 'unknown',
        },
      ],
    };
    const phases: Schemas['ResponsePhasePage'] = {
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
    };
    mockFetch
      .mockResolvedValueOnce(jsonResponse(acquisitions))
      .mockResolvedValueOnce(jsonResponse(events))
      .mockResolvedValueOnce(jsonResponse(phases));
    expect((await responseInputAPI.acquisitions(id, second, {})).acquisitions[0]).toMatchObject({
      identity_status: 'legacy_proven',
      native_origin: { kind: 'sample_collection' },
    });
    expect((await responseInputAPI.events(id, second, {})).events[0].event_ts_utc).toBeNull();
    expect((await responseInputAPI.phases(id, second, {})).phases[0].end_time_hours).toBeNull();
    expect(mockFetch.mock.calls.map(([url]) => new URL(String(url)).pathname)).toEqual([
      '/api/experiments/aaaaaaaa-1111-4222-8333-444444444444/response-input-runs/bbbbbbbb-1111-4222-8333-444444444444/acquisitions',
      '/api/experiments/aaaaaaaa-1111-4222-8333-444444444444/response-input-runs/bbbbbbbb-1111-4222-8333-444444444444/events',
      '/api/experiments/aaaaaaaa-1111-4222-8333-444444444444/response-input-runs/bbbbbbbb-1111-4222-8333-444444444444/phases',
    ]);
  });

  it('resolves inactive metric UUIDs at the literal metric-types route with no approval inference', async () => {
    const result: Schemas['SelectedMetricsRead'] = { metrics: [metric], catalogue_epoch: '7' };
    mockFetch.mockResolvedValue(jsonResponse(result));
    expect((await responseInputAPI.metrics([id])).metrics[0].is_active).toBe(false);
    expect(String(mockFetch.mock.calls[0][0])).toContain(
      '/metric-types/selected?ids=aaaaaaaa-1111-4222-8333-444444444444'
    );
  });

  it('preserves absent choices and returns supplied rate evidence', async () => {
    const legacy: Schemas['SelectedMetricsRead'] = { metrics: [metric], catalogue_epoch: '1' };
    const choice: Schemas['ResponseRateChoice'] = {
      approval: {
        fit: 'log_linear',
        input_basis: { unit_id: null, dimensionless: true },
        output_unit_id: id,
        rationale: 'Reviewed.',
      },
      relation: { output_unit_id: id, numerator_unit_id: null },
    };
    const current = { ...legacy, metrics: [{ ...metric, rate_choices: [choice] }] };
    mockFetch
      .mockResolvedValueOnce(jsonResponse(legacy))
      .mockResolvedValueOnce(jsonResponse(current));
    expect((await responseInputAPI.metrics([id])).metrics[0].rate_choices).toBeUndefined();
    expect((await responseInputAPI.metrics([id])).metrics[0].rate_choices).toMatchObject([
      { approval: { fit: 'log_linear', rationale: 'Reviewed.' } },
    ]);
  });
});
