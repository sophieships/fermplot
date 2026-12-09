import { describe, expect, it } from 'vitest';
import { runDataWireFixture } from '@/__tests__/fixtures/run';
import {
  FIXTURE_ACQUISITION_ID,
  FIXTURE_SERIES_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import type { components } from '../../generated/openapi';
import { decodeRunData } from '../run-series';

const runAId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';

const packedVariable: components['schemas']['RunDataVariable'] = {
  acquisition_id: FIXTURE_ACQUISITION_ID,
  descriptor: fixtureDescriptor(),
  series_id: FIXTURE_SERIES_ID,
  variable_name: 'ph',
  variable_display_name: 'pH',
  unit: null,
  times: [0, 1, 2],
  values: [7, 6, 5],
  original_point_count: 3,
  downsampled: false,
  median_interval_hours: 1,
  terminal_gap_reason: 'source_unavailable',
  observation_origins: {
    kind: 'source_cell',
    data_source_id: runAId,
    column_name: 'pH',
    row_steps: [9, -2, 0],
  },
  qualities: 'good',
  breaks: [[1, 'cadence']],
};

describe('decodeRunData', () => {
  it('expands signed row steps, uniform quality and sparse breaks in point order', () => {
    const {
      variables: [variable],
    } = decodeRunData(runDataWireFixture({ variables: [packedVariable] }));
    expect(variable.observation_origins).toEqual(
      [9, 7, 7].map((row_index) => ({
        kind: 'source_cell',
        data_source_id: runAId,
        column_name: 'pH',
        row_index,
      }))
    );
    expect(variable.qualities).toEqual(['good', 'good', 'good']);
    expect(variable.gap_after).toEqual([false, true, false]);
    expect(variable.gap_reasons).toEqual([null, 'cadence', null]);
    expect(variable.terminal_gap_reason).toBe('source_unavailable');
  });

  it('keeps mixed origins and mixed qualities in order', () => {
    const origins: Exclude<
      typeof packedVariable.observation_origins,
      components['schemas']['SourceCellOriginColumn']
    > = [fixtureOrigin(3), { kind: 'manual_entry', entry_id: runAId }, fixtureOrigin(1)];
    const qualities: typeof packedVariable.qualities = ['good', 'suspect', 'good'];
    const {
      variables: [variable],
    } = decodeRunData(
      runDataWireFixture({
        variables: [{ ...packedVariable, observation_origins: origins, qualities }],
      })
    );
    expect(variable.observation_origins).toEqual(origins);
    expect(variable.qualities).toEqual(qualities);
  });

  it.each<[Partial<typeof packedVariable>, string]>([
    [{ values: [7, 6] }, 'values must contain 3 points'],
    [{ original_point_count: 2 }, 'original_point_count'],
    [
      {
        observation_origins: {
          kind: 'source_cell',
          data_source_id: runAId,
          column_name: 'pH',
          row_steps: [9, -10, 0],
        },
      },
      'row_steps decodes to an invalid row index',
    ],
    [{ breaks: [[2, 'cadence']] }, 'breaks must name a reason'],
  ])('refuses malformed columns %j', (change, message) => {
    expect(() =>
      decodeRunData(runDataWireFixture({ variables: [{ ...packedVariable, ...change }] }))
    ).toThrow(message);
  });
});

describe('run-data assay groups', () => {
  const group: components['schemas']['RunAssayPlotGroup'] = {
    descriptor: fixtureDescriptor(),
    acquisition_id: FIXTURE_ACQUISITION_ID,
    metric_code: 'glucose',
    metric_display_name: 'Glucose',
    canonical_status: 'converted',
    unit_symbol: 'mg/L',
    positions: [0, 2],
    ids: ['a', 'c'],
    sample_ids: ['sample-a', 'sample-c'],
    observation_origins: [fixtureOrigin(7), fixtureOrigin(2)],
    reported_values: [500, 1000],
    canonical_values: [0.5, 1],
    qualities: ['good', 'suspect'],
    censoring: [null, null],
  };
  const otherGroup: typeof group = {
    ...group,
    metric_code: 'titer',
    metric_display_name: 'Titer',
    positions: [1],
    ids: ['b'],
    sample_ids: ['sample-b'],
    observation_origins: [fixtureOrigin(4)],
    reported_values: [300],
    canonical_values: [0.3],
    qualities: ['good'],
    censoring: [null],
  };

  it('restores the original order within each lane and keeps the assay coordinates', () => {
    const data = decodeRunData(
      runDataWireFixture({
        assay_results: [group, otherGroup],
        assay_result_total: 7,
        assay_censored_results: [{ ...otherGroup, positions: [0], censoring: ['left'] }],
        assay_censored_total: 1,
      })
    );
    expect(data.assay_result_total).toBe(7);
    expect(
      data.assay_results.map((row) => [row.id, row.metric_code, row.canonical_value_numeric])
    ).toEqual([
      ['a', 'glucose', 0.5],
      ['b', 'titer', 0.3],
      ['c', 'glucose', 1],
    ]);
    expect(data.assay_results[2]).toMatchObject({
      observation_origin: fixtureOrigin(2),
      quality: 'suspect',
      sample_id: 'sample-c',
      value_numeric: 1000,
      unit_symbol: 'mg/L',
    });
    expect(data.assay_censored_results[0]).toMatchObject({ id: 'b', censoring: 'left' });
  });

  it.each<[Partial<typeof group>, string]>([
    [{ sample_ids: [] }, 'sample_ids must contain 2 points'],
    [{ positions: [0, 0] }, 'positions must be distinct'],
    [{ positions: [0, 2] }, 'positions must fill the returned lane'],
  ])('refuses an incomplete assay lane %j', (change, message) => {
    expect(() =>
      decodeRunData(
        runDataWireFixture({
          assay_results: [{ ...group, ...change }],
          assay_result_total: 2,
        })
      )
    ).toThrow(message);
  });
});
