import { describe, expect, it } from 'vitest';
import { seriesOf } from '@/__tests__/chart-series';
import type { KindedRunEventSummary } from '@/lib/api/endpoints/runs';
import {
  eventHoursNear,
  RUN_EVENT_SERIES_ID,
  runEventMarkers,
  runEventMarkLine,
} from '../run-event-markers';
import { buildRunTimeSeriesOption } from '../run-time-series-option';
import { defaultAxisAssignment } from './fixtures/axis-assignment';
import { TEST_CHART_THEME } from './fixtures/chart-theme';
import { fourUnitRun } from './fixtures/synthetic-runs';

function event(overrides: Partial<KindedRunEventSummary> & { id: string }): KindedRunEventSummary {
  return {
    event_ts_utc: null,
    description: null,
    created_by: null,
    event_type: 'inoculation',
    event_kind: overrides.event_type ?? 'inoculation',
    time_source: 'synthetic',
    created_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

const EVENTS: KindedRunEventSummary[] = [
  event({ id: 'e1', event_type: 'inoculation', event_ts_utc: '2026-01-01T00:00:00Z' }),
  event({ id: 'e2', event_type: 'feed_start', event_ts_utc: '2026-01-01T02:00:00Z' }),
];

describe('runEventMarkers', () => {
  it('places each event at its elapsed hours, labelled as a word, with its kind', () => {
    expect(runEventMarkers(fourUnitRun, EVENTS)).toEqual([
      { hours: 0, label: 'Inoculation', kind: 'inoculation' },
      { hours: 2, label: 'Feed start', kind: 'feed_start' },
    ]);
  });

  it.each([
    [
      'the run data has no origin',
      { ...fourUnitRun, origin_ts_utc: null, origin_kind: null },
      EVENTS,
    ],
    ['an event carries no timestamp', fourUnitRun, [event({ id: 'e3', event_ts_utc: null })]],
  ])('places nothing when %s', (_name, data, events) => {
    expect(runEventMarkers(data, events)).toEqual([]);
  });

  it('uses the run-data origin that defines curve time', () => {
    const rebased = {
      ...fourUnitRun,
      origin_ts_utc: '2025-12-31T23:00:00Z',
      samples: [],
      assay_results: [],
      sample_total: 0,
      assay_result_total: 0,
      assay_censored_results: [],
      assay_censored_total: 0,
      events: [],
      phases: [],
      metric_definitions: [],
      unified_time: [1, 2, 3, 4],
    };

    expect(runEventMarkers(rebased, EVENTS).map((marker) => marker.hours)).toEqual([1, 3]);
  });
});

it('draws one rule for events at the same hour', () => {
  const markLine = runEventMarkLine(
    [
      { hours: 2, label: 'Feed start' },
      { hours: 2, label: 'Production start' },
    ],
    TEST_CHART_THEME
  );

  expect(markLine?.data).toEqual([{ xAxis: 2, name: 'Feed start · Production start' }]);
});

function legendData(option: ReturnType<typeof buildRunTimeSeriesOption>): string[] {
  return (option.legend as { data: string[] }).data;
}

describe('eventHoursNear', () => {
  const markers = [
    { hours: 4, label: 'Antifoam addition', kind: 'antifoam_addition' },
    { hours: 4.5, label: 'Feed start', kind: 'feed_start' },
  ];
  const toPx = (hours: number) => hours * 10;
  const inPlot = () => true;

  it.each([
    [41, 4],
    [44, 4.5],
    [49, 4.5],
    [50, null],
    [35, null],
  ])('finds the event drawn nearest %i px, if within reach', (pointerPx, hours) => {
    expect(eventHoursNear(markers, pointerPx, toPx, inPlot)).toBe(hours);
  });
});

describe('buildRunTimeSeriesOption event markers', () => {
  function optionWith(events?: KindedRunEventSummary[]) {
    return buildRunTimeSeriesOption(fourUnitRun, defaultAxisAssignment(fourUnitRun.variables), {
      theme: TEST_CHART_THEME,
      width: 1200,
      events,
    });
  }

  it('draws the markers on a dedicated annotation series and on no variable', () => {
    const series = seriesOf(optionWith(EVENTS));
    const annotation = series.filter((entry) => entry.id === RUN_EVENT_SERIES_ID);

    expect(annotation).toHaveLength(1);
    expect((annotation[0].markLine as { data: unknown[] }).data).toEqual([
      { xAxis: 2, name: 'Feed start' },
    ]);
    expect(annotation[0]).toMatchObject({
      type: 'custom',
      silent: true,
      animation: false,
      tooltip: { show: false },
      xAxisIndex: 0,
      yAxisIndex: 0,
    });
    for (const entry of series) {
      if (entry.id === RUN_EVENT_SERIES_ID) continue;
      expect(entry.markLine).toBeUndefined();
    }
  });

  it('keeps the annotation series out of the legend and every variable in it', () => {
    const option = optionWith(EVENTS);
    const names = seriesOf(option)
      .filter((entry) => entry.id !== RUN_EVENT_SERIES_ID)
      .map((entry) => entry.name as string);

    expect(legendData(option)).toEqual(names);
    expect(legendData(option)).not.toContain(RUN_EVENT_SERIES_ID);
  });
});
