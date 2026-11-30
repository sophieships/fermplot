// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { ValidationError } from '../../errors';
import { curationAPI } from '../curation';
import { metricMappingsAPI } from '../metric-mappings';

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: {
    origin: 'http://localhost:3100',
  },
  writable: true,
});

const runId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const mappingId = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
const point = {
  data_source_id: 'cccccccc-cccc-cccc-cccc-cccccccccccc',
  column_name: 'OD 600 (AU)',
  row_index: 3,
};
const actionId = 'dddddddd-dddd-dddd-dddd-dddddddddddd';

const actionResponse = {
  id: actionId,
  action_type: 'mark_suspect',
  status: 'applied',
  replay_outcomes: [],
  actor: 'curator',
  reason: 'Review point',
  note: null,
  affected_count: 1,
  selection_query: null,
  before_state: { measurements: [] },
  after_state: { measurements: [] },
  audit_target_metadata: { run_ids: [runId] },
  reversed_action_id: null,
  reversed_by_action_id: null,
  created_at: '2026-05-10T00:00:00Z',
  updated_at: '2026-05-10T00:00:00Z',
  run_data_revisions: [{ run_id: runId, data_revision: '1' }],
};

const mappingResponse = {
  id: mappingId,
  data_source_id: 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee',
  run_id: runId,
  original_column: 'OD 600 (AU)',
  current_metric: {
    id: 'ffffffff-ffff-ffff-ffff-ffffffffffff',
    code: 'od_600',
    display_name: 'OD 600',
    version: 1,
    is_reviewed: true,
  },
  unit: {
    id: '11111111-1111-1111-1111-111111111111',
    symbol: 'AU',
    name: 'absorbance unit',
    unit_type: 'signal',
  },
  unit_resolution: 'resolved',
  unit_symbol_raw: 'AU',
  resolution_method: 'auto_created',
  confidence: 0,
  candidates: [],
  is_confirmed: false,
  source_profile: null,
  data_source: {
    id: 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee',
    run_id: runId,
    source_type: 'csv_upload',
    source_name: 'run.csv',
    uploaded_file_id: null,
    uploaded_filename: null,
    checksum: null,
    ingested_at: null,
  },
  source_data_context: {
    raw_count: 2,
    unit_raw_values: ['AU'],
    time_hours_min: 0,
    time_hours_max: 1,
    value_numeric_min: 0.1,
    value_numeric_max: 0.5,
    sample_values: [],
  },
  created_at: '2026-05-10T00:00:00Z',
  updated_at: '2026-05-10T00:00:00Z',
};

describe('curation and metric mapping API clients', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('validates and posts curation selection actions', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(actionResponse));

    const result = await curationAPI.markSuspect(
      { points: [point], reason: 'Review point' },
      'ui-curation-key'
    );

    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:3100/api/curation/measurements/mark-suspect',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ points: [point], reason: 'Review point' }),
      })
    );
    expect(new Headers(mockFetch.mock.lastCall![1].headers).get('Idempotency-Key')).toBe(
      'ui-curation-key'
    );
    expect(result.action_type).toBe('mark_suspect');
    expect(result.run_data_revisions).toEqual([{ run_id: runId, data_revision: '1' }]);
  });

  it("reads a run's stored points for curation selection", async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        run_id: runId,
        total: 1,
        measurements: [
          {
            ...point,
            run_id: runId,
            measurement_type_id: mappingResponse.current_metric.id,
            variable_name: 'od_600',
            unit: 'AU',
            time_hours: 1.5,
            value_numeric: 0.4,
            quality: 'good',
            curated_value_numeric: 0.45,
            curated_quality: 'suspect',
          },
        ],
      })
    );

    const result = await curationAPI.listMetricMeasurements(runId, {
      measurementTypeId: mappingResponse.current_metric.id,
      startHours: 1,
      endHours: null,
    });

    expect(mockFetch).toHaveBeenCalledWith(
      `http://localhost:3100/api/data/normalized?run_id=${runId}&measurement_type_id=${mappingResponse.current_metric.id}&start_hours=1`,
      expect.objectContaining({ method: 'GET' })
    );
    expect(result.measurements).toEqual([
      {
        ...point,
        measurement_type_id: mappingResponse.current_metric.id,
        unit: 'AU',
        time_hours: 1.5,
        value_numeric: 0.4,
        curated_value_numeric: 0.45,
        curated_quality: 'suspect',
      },
    ]);
  });

  it('posts a value edit of one point', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse({ ...actionResponse, action_type: 'edit_value' }));

    const edit = {
      point,
      measurement_type_id: '99999999-9999-9999-9999-999999999991',
      unit: null,
      reason: 'Transcription error',
      value_numeric: 1.5,
    };
    await curationAPI.editValue(edit, 'ui-edit-key');

    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:3100/api/curation/measurements/edit-value',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify(edit),
      })
    );
  });

  it('rejects invalid edit-value requests before sending', async () => {
    expect(() =>
      curationAPI.editValue(
        {
          point,
          measurement_type_id: '99999999-9999-9999-9999-999999999991',
          unit: 'AU',
          reason: 'Bad payload',
          value_numeric: Number.NaN,
        },
        'ui-edit-key'
      )
    ).toThrow(ValidationError);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('loads and confirms metric mappings with response schemas', async () => {
    mockFetch
      .mockResolvedValueOnce(
        jsonResponse({
          mappings: [mappingResponse],
          total: 1,
          limit: 200,
          offset: 0,
          has_more: false,
        })
      )
      .mockResolvedValueOnce(jsonResponse({ ...mappingResponse, is_confirmed: true }));

    const mappings = await metricMappingsAPI.listForRun(runId, { confirmation_state: 'all' });
    const confirmed = await metricMappingsAPI.confirm(mappingId, 'ui-confirm-key');

    expect(mappings.mappings[0].original_column).toBe('OD 600 (AU)');
    expect(confirmed.is_confirmed).toBe(true);
    expect(new Headers(mockFetch.mock.lastCall![1].headers).get('Idempotency-Key')).toBe(
      'ui-confirm-key'
    );
    expect(mockFetch).toHaveBeenNthCalledWith(
      1,
      `http://localhost:3100/api/runs/${runId}/metric-mappings?confirmation_state=all`,
      expect.any(Object)
    );
  });

  it('reads a column with no stored points as an unknown row count', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        mappings: [
          {
            ...mappingResponse,
            source_data_context: { raw_count: null, unit_raw_values: [], sample_values: [] },
          },
        ],
        total: 1,
        limit: 200,
        offset: 0,
        has_more: false,
      })
    );

    const result = await metricMappingsAPI.listForRun(runId, { confirmation_state: 'all' });

    expect(result.mappings[0].source_data_context.raw_count).toBeNull();
  });

  it.each(['resolved', 'absent', 'absent_default', 'explicit_unresolved'])(
    'retains unit resolution %s and the reported symbol',
    async (unitResolution) => {
      mockFetch.mockResolvedValueOnce(
        jsonResponse({
          ...mappingResponse,
          unit_resolution: unitResolution,
          unit_symbol_raw: 'source symbol',
        })
      );

      const result = await metricMappingsAPI.update(
        mappingId,
        { clear_unit: true },
        'ui-update-key'
      );
      expect(result.unit_resolution).toBe(unitResolution);
      expect(result.unit_symbol_raw).toBe('source symbol');
    }
  );
});
