// @vitest-environment happy-dom

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { metricMapping } from '@/__tests__/test-utils';
import { ValidationError } from '../../errors';
import type { components } from '../../generated/openapi';
import { curationAPI } from '../curation';
import { type MetricMapping, metricMappingsAPI } from '../metric-mappings';
import { curationMutationFixture } from './curation-fixtures';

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

const actionResponse = curationMutationFixture(runId, {
  run_data_revisions: [{ run_id: runId, data_revision: '1' }],
});

const mappingResponse = {
  ...metricMapping,
  data_source: { ...metricMapping.data_source, source_name: 'run.csv' },
  source_data_context: {
    ...metricMapping.source_data_context,
    time_hours_min: 0,
    time_hours_max: 1,
    value_numeric_min: 0.1,
    value_numeric_max: 0.5,
  },
};

describe('curation and metric mapping API clients', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('validates and posts curation selection actions', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(actionResponse));

    const result = await curationAPI.markSuspect(
      { points: [point], reason: 'Review point', change_reason: 'data_curation' },
      'ui-curation-key'
    );

    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:3100/api/curation/measurements/mark-suspect',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          points: [point],
          reason: 'Review point',
          change_reason: 'data_curation',
        }),
      })
    );
    expect(new Headers(mockFetch.mock.lastCall![1].headers).get('Idempotency-Key')).toBe(
      'ui-curation-key'
    );
    expect(result.action_type).toBe('mark_suspect');
    expect(result.run_data_revisions).toEqual([
      { run_id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', data_revision: '1' },
    ]);
  });

  it('rejects a noncanonical curation revision', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse(
        curationMutationFixture(runId, {
          run_data_revisions: [{ run_id: runId, data_revision: '9223372036854775808' }],
        })
      )
    );

    await expect(
      curationAPI.markSuspect(
        { points: [point], reason: 'Review point', change_reason: 'data_curation' },
        'ui-curation-key'
      )
    ).rejects.toMatchObject({
      name: 'ValidationError',
      errors: { issues: [{ path: ['run_data_revisions', 0, 'data_revision'] }] },
    });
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
            measurement_type_version: null,
            unit_resolution: 'resolved',
            ts_utc: null,
            validation_flags: null,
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
      } satisfies components['schemas']['StoredPointsResponse'])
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
      change_reason: 'correction' as const,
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
          change_reason: 'correction',
        },
        'ui-edit-key'
      )
    ).toThrow(ValidationError);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('loads and confirms metric mappings', async () => {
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

  it('sends a keyed PATCH when clearing a mapping unit', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        ...mappingResponse,
        unit: null,
        unit_resolution: 'explicit_unresolved',
        unit_symbol_raw: 'source symbol',
      } satisfies MetricMapping)
    );

    const result = await metricMappingsAPI.update(mappingId, { clear_unit: true }, 'ui-update-key');

    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:3100/api/metric-mappings/bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',
      expect.objectContaining({ method: 'PATCH', body: '{"clear_unit":true}' })
    );
    expect(new Headers(mockFetch.mock.lastCall![1].headers).get('Idempotency-Key')).toBe(
      'ui-update-key'
    );
    expect(result.unit_resolution).toBe('explicit_unresolved');
    expect(result.unit_symbol_raw).toBe('source symbol');
  });
});
