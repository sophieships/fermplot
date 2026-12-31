import { describe, expect, it } from 'vitest';
import { seriesOf } from '@/__tests__/chart-series';
import type { KindedRunEventSummary } from '@/lib/api/endpoints/runs';
import {
  eventHoursNear,
  eventLabelsAt,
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

  it('places imported hours without an origin and shows the source on hover', () => {
    const markers = runEventMarkers({ ...fourUnitRun, origin_ts_utc: null }, [
      event({
        id: 'log',
        event_type: 'feed_start',
        source: {
          filename: 'Run.xlsx',
          sheet: 'Events',
          row: 4,
          sha256: 'a'.repeat(64),
          multiple: false,
          hours: 2,
        },
      }),
    ]);
    expect(eventLabelsAt(markers, 2)).toEqual(['Feed start · Run.xlsx · Events · row 4']);
  });

  it('labels temperature and production transitions without calling them induction', () => {
    const transitions = ['temperature_shift', 'production_start', 'induction'].map(
      (event_type, index) =>
        event({
          id: `transition-${index}`,
          event_type,
          event_ts_utc: '2026-01-01T01:00:00Z',
        })
    );

    expect(runEventMarkers(fourUnitRun, transitions).map((marker) => marker.label)).toEqual([
      'Temperature shift',
      'Production start',
      'Induction',
    ]);
  });

  it('keeps the raw code for an event type that humanises to nothing', () => {
    const odd = event({
      id: 'e5',
      event_type: '__',
      event_kind: 'unassigned',
      event_ts_utc: '2026-01-01T01:00:00Z',
    });

    expect(runEventMarkers(fourUnitRun, [odd]).map((marker) => marker.label)).toEqual(['__']);
  });

  it('orders the markers by time whatever order they arrive in', () => {
    expect(runEventMarkers(fourUnitRun, [EVENTS[1], EVENTS[0]]).map((m) => m.hours)).toEqual([
      0, 2,
    ]);
  });

  it.each([
    ['there are no events', fourUnitRun, []],
    [
      'the run data has no origin',
      { ...fourUnitRun, origin_ts_utc: null, origin_kind: null },
      EVENTS,
    ],
    ['an event carries no timestamp', fourUnitRun, [event({ id: 'e3', event_ts_utc: null })]],
    [
      'an event falls outside the plotted span',
      fourUnitRun,
      [event({ id: 'e4', event_ts_utc: '2025-01-01T00:00:00Z' })],
    ],
  ])('places nothing when %s', (_name, data, events) => {
    expect(runEventMarkers(data, events)).toEqual([]);
  });

  // `Math.min(...times)` throws RangeError past ~125k arguments.
  it('finds the plotted span of a run too long to spread onto the stack', () => {
    const unified_time = Array.from({ length: 200_000 }, (_, index) => index * 0.01);
    const longRun = { ...fourUnitRun, unified_time, variables: [] };

    expect(runEventMarkers(longRun, EVENTS).map((marker) => marker.hours)).toEqual([0, 2]);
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

describe('runEventMarkLine', () => {
  it('draws one thin solid rule per event in the event colour, unanimated', () => {
    const markLine = runEventMarkLine(runEventMarkers(fourUnitRun, EVENTS), TEST_CHART_THEME);

    expect(markLine?.data).toEqual([
      { xAxis: 0, name: 'Inoculation' },
      { xAxis: 2, name: 'Feed start' },
    ]);
    expect(markLine?.lineStyle).toMatchObject({
      color: TEST_CHART_THEME.event,
      type: 'solid',
      width: 1,
    });
    expect(markLine?.animation).toBe(false);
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

  it('draws nothing at all when the run has no markers', () => {
    expect(runEventMarkLine([], TEST_CHART_THEME)).toBeUndefined();
  });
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

  it('passes over an event zoomed out of the plot', () => {
    // The plot starts at 41 px: the event at 40 px is out of view, though nearer.
    expect(eventHoursNear(markers, 41, toPx, (px) => px >= 41)).toBe(4.5);
  });
});

describe('eventLabelsAt', () => {
  it('names every event at the hour once', () => {
    expect(
      eventLabelsAt(
        [
          { hours: 4, label: 'Feed start' },
          { hours: 4, label: 'Production start' },
          { hours: 4, label: 'Feed start' },
          { hours: 5, label: 'Antifoam addition' },
        ],
        4
      )
    ).toEqual(['Feed start', 'Production start']);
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

  it.each([
    ['an empty event list', [] as KindedRunEventSummary[]],
    ['no events at all', undefined],
  ])('adds no annotation series for %s', (_name, events) => {
    const series = seriesOf(optionWith(events));

    expect(series.some((entry) => entry.id === RUN_EVENT_SERIES_ID)).toBe(false);
    for (const entry of series) expect(entry.markLine).toBeUndefined();
  });
});
