import { describe, expect, it } from 'vitest';
import { artifactFixture, artifactRenderOptions as options } from '@/__tests__/artifact-fixtures';
import type { ProcessPhase, RunEventSummary } from '@/lib/api/endpoints/runs';
import { type SeriesPayload, SeriesPayloadSchema } from '@/lib/validation/artifacts.schema';
import { renderArtifact } from '../render-artifact';
import { retainedPointTable, seriesCharts, seriesNotices } from '../series-rendering';

const RUN_A = '64810e7e-e135-4bac-88bb-76d9e68a1663';
const RUN_B = '3f54e5fe-b557-4c42-8ee3-fd0e52d5ba77';
const OTHER_RUN = '0b6f3a52-2f53-4c43-9b55-0f0d1c3a7e11';
const ENTRY_ID = '9d2e8f4c-1b3a-4c5d-8e6f-7a8b9c0d1e2f';
const SAMPLE_ID = '5a6b7c8d-9e0f-4a1b-8c2d-3e4f5a6b7c8d';
const MEASUREMENT_TYPE_ID = '1f2e3d4c-5b6a-4978-8a9b-0c1d2e3f4a5b';
const SOURCE_ID = '3c7ffd0e-d7c0-4a5a-9e85-ec0e606cda8b';

function fixture(): SeriesPayload {
  return SeriesPayloadSchema.parse(artifactFixture('timeseries-v1'));
}

function validated(payload: SeriesPayload): SeriesPayload {
  return SeriesPayloadSchema.parse(payload);
}

function event(eventType: string, at: string | null): RunEventSummary {
  return {
    description: null,
    created_by: null,
    id: `${eventType}-${at}`,
    event_type: eventType,
    event_ts_utc: at,
    time_source: 'recorded',
    created_at: '2026-01-01T00:00:00Z',
  };
}

function phase(runId: string, phaseType: string, fields: Partial<ProcessPhase>): ProcessPhase {
  return {
    start_event_id: null,
    end_event_id: null,
    start_ts_utc: null,
    end_ts_utc: null,
    start_time_hours: null,
    end_time_hours: null,
    description: null,
    metadata: null,
    id: `${runId}-${phaseType}`,
    run_id: runId,
    phase_type: phaseType,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...fields,
  };
}

function startRunAt(payload: SeriesPayload, index: number, origin: string | null): void {
  payload.runs[index].origin_ts_utc = origin;
  payload.runs[index].view.run_origin_ts_utc = origin;
}

function anchorRunAt(payload: SeriesPayload, index: number, anchor: string): void {
  payload.runs[index].view = {
    ...payload.runs[index].view,
    frame: 'anchor_relative',
    anchor_event_id: '7e1d2c3b-4a59-4687-9a8b-7c6d5e4f3a2b',
    anchor_event_type: 'inoculation',
    anchor_ts_utc: anchor,
  };
}

function onlyChart(payload: SeriesPayload) {
  const charts = seriesCharts(payload);
  expect(charts).toHaveLength(1);
  return charts[0];
}

describe('series charts', () => {
  it('draws one chart per variable and unit, each table listing only its own points', () => {
    const payload = fixture();
    payload.series[1].unit = 'mg/L-artifact';
    const charts = seriesCharts(validated(payload));
    expect(charts.map((chart) => chart.unit)).toEqual(['g/L-artifact', 'mg/L-artifact']);
    expect(charts.map((chart) => chart.series.map((series) => series.name))).toEqual([
      ['Artifact run 0'],
      ['Artifact run 1'],
    ]);
    const tables = charts.map((chart) => retainedPointTable(payload, chart, options));
    expect(tables.map((table) => table.rows.map((row) => row.cells[3].value))).toEqual([
      [1, 3, 5],
      [2, 6, 10],
    ]);
  });

  it('draws two variables on separate charts', () => {
    const payload = fixture();
    payload.series[1].variable_name = 'synthetic_artifact_purity';
    payload.series[1].variable_display_name = 'Synthetic artifact purity';
    const charts = seriesCharts(validated(payload));
    expect(charts.map((chart) => chart.metricName)).toEqual([
      'Synthetic artifact titer',
      'Synthetic artifact purity',
    ]);
  });

  it('spans the x axis from the first to the last reading', () => {
    expect(onlyChart(fixture()).xDomain).toEqual([0, 2]);
  });

  it('gives a chart whose readings share one time an axis one hour wide', () => {
    const payload = fixture();
    for (const series of payload.series) {
      series.times = series.times.map(() => 5);
    }
    expect(onlyChart(validated(payload)).xDomain).toEqual([5, 6]);
  });

  it('gives a chart with no readings the axis from 0 to 1', () => {
    const payload = fixture();
    for (const series of payload.series) {
      Object.assign(series, {
        observation_origins: [],
        times: [],
        timestamps: [],
        values: [],
        qualities: [],
        gap_after: [],
        original_point_count: 0,
        retained_point_count: 0,
        excluded_point_count: 0,
      });
    }
    expect(onlyChart(validated(payload)).xDomain).toEqual([0, 1]);
  });
});

describe('event bands', () => {
  it('places each event at its hours from its own run start and spans an event across runs', () => {
    const payload = fixture();
    startRunAt(payload, 1, '2026-01-01T02:00:00Z');
    payload.events = {
      [RUN_A]: [
        event('inoculation', '2026-01-01T01:00:00Z'),
        event('feed_start', '2026-01-01T00:30:00Z'),
        event('sampling', '2026-01-01T01:30:00Z'),
      ],
      [RUN_B]: [event('inoculation', '2026-01-01T05:00:00Z')],
    };
    expect(onlyChart(validated(payload)).eventBands).toEqual([
      { label: 'Feed start', from: 0.5, to: 0.5 },
      { label: 'Inoculation', from: 1, to: 3 },
      { label: 'Sampling', from: 1.5, to: 1.5 },
    ]);
  });

  it('measures an anchored run from its anchor and an absolute run from the epoch', () => {
    const anchored = fixture();
    anchorRunAt(anchored, 0, '2026-01-01T01:00:00Z');
    anchored.events = { [RUN_A]: [event('harvest', '2026-01-01T04:00:00Z')] };
    expect(onlyChart(validated(anchored)).eventBands).toEqual([
      { label: 'Harvest', from: 3, to: 3 },
    ]);

    const absolute = fixture();
    absolute.runs[0].view.frame = 'absolute';
    absolute.events = { [RUN_A]: [event('harvest', '2026-01-01T01:00:00Z')] };
    expect(onlyChart(validated(absolute)).eventBands).toEqual([
      { label: 'Harvest', from: 490897, to: 490897 },
    ]);
  });

  it('leaves out events it cannot place on this chart', () => {
    const payload = fixture();
    startRunAt(payload, 1, null);
    payload.runs.push({ ...payload.runs[0], run_id: OTHER_RUN });
    payload.events = {
      [RUN_A]: [event('feed_start', null), event('sampling', 'not a time')],
      [RUN_B]: [event('inoculation', '2026-01-01T05:00:00Z')],
      [OTHER_RUN]: [event('harvest', '2026-01-01T01:00:00Z')],
    };
    expect(onlyChart(validated(payload)).eventBands).toEqual([]);
  });

  it('leaves out events of a run that has no view on the chart', () => {
    const payload = fixture();
    payload.runs = [payload.runs[0]];
    payload.events = {
      [RUN_A]: [event('feed_start', '2026-01-01T00:30:00Z')],
      [RUN_B]: [event('inoculation', '2026-01-01T05:00:00Z')],
    };
    expect(onlyChart(validated(payload)).eventBands).toEqual([
      { label: 'Feed start', from: 0.5, to: 0.5 },
    ]);
  });
});

describe('phase bands', () => {
  it('measures each phase from its own run start and spans a phase type across runs', () => {
    const payload = fixture();
    startRunAt(payload, 1, '2026-01-01T02:00:00Z');
    payload.phases = {
      [RUN_A]: [
        phase(RUN_A, 'production', {
          start_ts_utc: '2026-01-01T00:30:00Z',
          end_ts_utc: '2026-01-01T01:30:00Z',
        }),
        phase(RUN_A, 'batch', {
          start_ts_utc: '2026-01-01T00:00:00Z',
          end_ts_utc: '2026-01-01T00:15:00Z',
        }),
      ],
      [RUN_B]: [
        phase(RUN_B, 'production', {
          start_ts_utc: '2026-01-01T03:00:00Z',
          end_ts_utc: '2026-01-01T04:00:00Z',
        }),
      ],
    };
    expect(onlyChart(validated(payload)).phaseBands).toEqual([
      { label: 'Batch', from: 0, to: 0.25 },
      { label: 'Production', from: 0.5, to: 2 },
    ]);
  });

  it('draws a phase timed only in run hours on a chart in run hours', () => {
    const payload = fixture();
    payload.phases = {
      [RUN_A]: [phase(RUN_A, 'production', { start_time_hours: 0.25, end_time_hours: 1.75 })],
    };
    expect(onlyChart(validated(payload)).phaseBands).toEqual([
      { label: 'Production', from: 0.25, to: 1.75 },
    ]);
  });

  it('drops a phase timed only in run hours from an anchored chart', () => {
    const payload = fixture();
    anchorRunAt(payload, 0, '2026-01-01T01:00:00Z');
    payload.phases = {
      [RUN_A]: [
        phase(RUN_A, 'production', { start_time_hours: 0.25, end_time_hours: 1.75 }),
        phase(RUN_A, 'harvest', {
          start_ts_utc: '2026-01-01T02:00:00Z',
          end_ts_utc: '2026-01-01T03:00:00Z',
        }),
      ],
    };
    expect(onlyChart(validated(payload)).phaseBands).toEqual([
      { label: 'Harvest', from: 1, to: 2 },
    ]);
  });

  it('falls back to run hours when the run has no start to measure a timestamp from', () => {
    const payload = fixture();
    startRunAt(payload, 0, null);
    payload.phases = {
      [RUN_A]: [
        phase(RUN_A, 'production', {
          start_ts_utc: '2026-01-01T00:30:00Z',
          end_ts_utc: '2026-01-01T01:30:00Z',
          start_time_hours: 0.25,
          end_time_hours: 1.75,
        }),
      ],
    };
    expect(onlyChart(validated(payload)).phaseBands).toEqual([
      { label: 'Production', from: 0.25, to: 1.75 },
    ]);
  });

  it('drops a phase that has no length, runs backward, has no end or has no run view', () => {
    const payload = fixture();
    payload.runs = [payload.runs[0]];
    payload.phases = {
      [RUN_A]: [
        phase(RUN_A, 'batch', { start_time_hours: 1, end_time_hours: 1 }),
        phase(RUN_A, 'production', { start_time_hours: 1.5, end_time_hours: 0.5 }),
        phase(RUN_A, 'harvest', { start_time_hours: -0.5 }),
        phase(RUN_A, 'cleaning', { end_time_hours: 0.5 }),
      ],
      [RUN_B]: [phase(RUN_B, 'feed', { start_time_hours: 0.25, end_time_hours: 1.75 })],
    };
    expect(onlyChart(validated(payload)).phaseBands).toEqual([]);
  });

  it('drops the phases of a run that is not on this chart', () => {
    const payload = fixture();
    payload.runs.push({ ...payload.runs[0], run_id: OTHER_RUN });
    payload.phases = {
      [OTHER_RUN]: [
        phase(OTHER_RUN, 'production', { start_time_hours: 0.25, end_time_hours: 1.75 }),
      ],
    };
    expect(onlyChart(validated(payload)).phaseBands).toEqual([]);
  });
});

describe('retained-point table', () => {
  it('says where each reading came from without its stored identity', () => {
    const payload = fixture();
    payload.series[0].observation_origins = [
      { kind: 'source_cell', data_source_id: SOURCE_ID, row_index: 0, column_name: 'probe' },
      {
        kind: 'assay_result',
        data_source_id: SOURCE_ID,
        sample_id: SAMPLE_ID,
        measurement_type_id: MEASUREMENT_TYPE_ID,
      },
      { kind: 'manual_entry', entry_id: ENTRY_ID },
    ];
    const valid = validated(payload);
    const table = retainedPointTable(valid, onlyChart(valid), options);
    const origin = table.columns.findIndex((column) => column.key === 'origin');
    expect(table.rows.slice(0, 3).map((row) => row.cells[origin].text)).toEqual([
      'probe row 0',
      'Assay sample',
      'Manual entry',
    ]);
  });

  it('leaves out the origin column when every reading has the same origin', () => {
    const payload = fixture();
    for (const series of payload.series) {
      series.observation_origins = series.times.map(() => ({
        kind: 'manual_entry' as const,
        entry_id: ENTRY_ID,
      }));
    }
    const valid = validated(payload);
    const table = retainedPointTable(valid, onlyChart(valid), options);
    expect(table.columns.map((column) => column.key)).toEqual([
      'run',
      'time',
      'timestamp',
      'value',
    ]);
  });

  it('prints a dash for a reading stored without a timestamp', () => {
    const payload = fixture();
    payload.series[0].timestamps[1] = null;
    const valid = validated(payload);
    const table = retainedPointTable(valid, onlyChart(valid), options);
    expect(table.rows.slice(0, 3).map((row) => row.cells[2].text)).toEqual([
      '1 Jan 2026, 00:00:00 UTC',
      '--',
      '1 Jan 2026, 02:00:00 UTC',
    ]);
  });

  it('heads the time column by what the chart axis measures', () => {
    const relative = fixture();
    expect(retainedPointTable(relative, onlyChart(relative), options).columns[1].label).toBe(
      'Elapsed hours'
    );

    const absolute = fixture();
    for (const series of absolute.series) series.frame = 'absolute';
    const valid = validated(absolute);
    expect(retainedPointTable(valid, onlyChart(valid), options).columns[1].label).toBe(
      'Hours since epoch'
    );
  });
});

describe('series notices', () => {
  it('raises no notice for a capture that kept every point', () => {
    expect(seriesNotices(fixture())).toEqual([]);
  });

  it('attributes omitted eligible points to downsampling', () => {
    const payload = fixture();
    const series = payload.series[0];
    const counts = {
      original_point_count: 1002,
      retained_point_count: 503,
      excluded_point_count: 499,
    };
    const times = Array.from({ length: 503 }, (_, i) => i);
    const reduced = validated({
      ...payload,
      ...counts,
      discovered_series: 1,
      series: [
        {
          ...series,
          ...counts,
          times,
          observation_origins: times.map((row_index) => ({
            ...series.observation_origins[0],
            row_index,
          })),
          timestamps: times.map(() => null),
          values: times,
          qualities: times.map(() => 'good'),
          gap_after: times.map(() => false),
        },
      ],
    });
    const { notices, facts } = renderArtifact(reduced, 'Titer', options);
    expect(notices.map((notice) => notice.code)).toEqual(['reduced']);
    expect(notices[0].message).toBe(
      'Downsampling with minmax v1 retained 503 of 1,002 eligible points and omitted 499.'
    );
    expect(facts).toContainEqual({
      label: 'Points',
      value: '503 of 1,002 eligible points retained',
    });
  });
});
