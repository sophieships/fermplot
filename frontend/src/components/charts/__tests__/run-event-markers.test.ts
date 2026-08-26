import { describe, expect, it } from 'vitest';
import type { RunEventSummary } from '@/lib/validation/runs.schema';
import { RUN_EVENT_SERIES_ID, runEventMarkers, runEventMarkLine } from '../run-event-markers';
import { buildRunTimeSeriesOption } from '../run-time-series-option';
import { defaultAxisAssignment } from './fixtures/axis-assignment';
import { TEST_CHART_THEME } from './fixtures/chart-theme';
import { fourUnitRun } from './fixtures/synthetic-runs';

/** The run's data spans t=0..3 h, so events are placed against this start. */
const RUN_START = '2026-01-01T00:00:00Z';

function event(overrides: Partial<RunEventSummary> & { id: string }): RunEventSummary {
  return {
    event_type: 'inoculation',
    time_source: 'synthetic',
    created_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

const EVENTS: RunEventSummary[] = [
  event({ id: 'e1', event_type: 'inoculation', event_ts_utc: '2026-01-01T00:00:00Z' }),
  event({ id: 'e2', event_type: 'feed_start', event_ts_utc: '2026-01-01T02:00:00Z' }),
];

describe('runEventMarkers', () => {
  // The label is the reader's word, not the wire's code: every chart that draws this
  // run's events -- panels, Compare, Overlay -- takes it from here, so they agree.
  it('places each event at its elapsed hours, labelled as a word', () => {
    expect(runEventMarkers(fourUnitRun, EVENTS, RUN_START)).toEqual([
      { hours: 0, label: 'Inoculation' },
      { hours: 2, label: 'Feed start' },
    ]);
  });

  it('keeps the raw code for an event type that humanises to nothing', () => {
    const odd = event({ id: 'e5', event_type: '__', event_ts_utc: '2026-01-01T01:00:00Z' });

    expect(runEventMarkers(fourUnitRun, [odd], RUN_START)).toEqual([{ hours: 1, label: '__' }]);
  });

  it('orders the markers by time whatever order they arrive in', () => {
    expect(
      runEventMarkers(fourUnitRun, [EVENTS[1], EVENTS[0]], RUN_START).map((m) => m.hours)
    ).toEqual([0, 2]);
  });

  it.each([
    ['no events', [] as RunEventSummary[], RUN_START],
    ['no run start to anchor them to', EVENTS, null],
  ])('places nothing when there are %s', (_name, events, start) => {
    expect(runEventMarkers(fourUnitRun, events, start)).toEqual([]);
  });

  it('ignores an event with no timestamp', () => {
    expect(
      runEventMarkers(fourUnitRun, [event({ id: 'e3', event_ts_utc: null })], RUN_START)
    ).toEqual([]);
  });

  // The span is read with a single pass, not `Math.min(...times)`: a spread past ~125k
  // arguments throws RangeError, and this call sits above the per-panel boundary.
  it('finds the plotted span of a run too long to spread onto the stack', () => {
    const unified_time = Array.from({ length: 200_000 }, (_, index) => index * 0.01);
    const longRun = { ...fourUnitRun, unified_time, variables: [] };

    expect(runEventMarkers(longRun, EVENTS, RUN_START)).toEqual([
      { hours: 0, label: 'Inoculation' },
      { hours: 2, label: 'Feed start' },
    ]);
  });

  // A marker outside the plotted span would rescale the whole chart to reach it,
  // squeezing the run itself against one edge -- the events tab still lists it.
  it('drops an event outside the plotted time span', () => {
    const outside = event({ id: 'e4', event_ts_utc: '2025-01-01T00:00:00Z' });

    expect(runEventMarkers(fourUnitRun, [outside], RUN_START)).toEqual([]);
  });
});

describe('runEventMarkLine', () => {
  it('draws one dashed line per event in the event colour, unanimated', () => {
    const markLine = runEventMarkLine(
      runEventMarkers(fourUnitRun, EVENTS, RUN_START),
      TEST_CHART_THEME
    );

    expect(markLine?.data).toEqual([
      { xAxis: 0, name: 'Inoculation' },
      { xAxis: 2, name: 'Feed start' },
    ]);
    expect(markLine?.lineStyle).toMatchObject({ color: TEST_CHART_THEME.event, type: 'dashed' });
    expect(markLine?.label).toMatchObject({ color: TEST_CHART_THEME.event });
    expect(markLine?.animation).toBe(false);
  });

  it('draws nothing at all when the run has no markers', () => {
    expect(runEventMarkLine([], TEST_CHART_THEME)).toBeUndefined();
  });
});

/** Every series in the option, whatever kind, as a plain record. */
function seriesOf(
  option: ReturnType<typeof buildRunTimeSeriesOption>
): Array<Record<string, unknown>> {
  return option.series as Array<Record<string, unknown>>;
}

function legendData(option: ReturnType<typeof buildRunTimeSeriesOption>): string[] {
  return (option.legend as { data: string[] }).data;
}

describe('buildRunTimeSeriesOption event markers', () => {
  function optionWith(events?: RunEventSummary[]) {
    return buildRunTimeSeriesOption(fourUnitRun, defaultAxisAssignment(fourUnitRun.variables), {
      theme: TEST_CHART_THEME,
      width: 1200,
      events,
      runStartTsUtc: RUN_START,
    });
  }

  // Events annotate the run, not a variable: a markLine belongs to the series
  // carrying it, so one hung on a curve is hidden with that curve.
  it('draws the markers on a dedicated annotation series and on no variable', () => {
    const series = seriesOf(optionWith(EVENTS));
    const annotation = series.filter((entry) => entry.id === RUN_EVENT_SERIES_ID);

    expect(annotation).toHaveLength(1);
    expect((annotation[0].markLine as { data: unknown[] }).data).toHaveLength(EVENTS.length);
    expect(annotation[0]).toMatchObject({
      type: 'line',
      data: [],
      silent: true,
      showSymbol: false,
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

  // An "__fermplot_run_events__" legend entry would be meaningless and clickable.
  it('keeps the annotation series out of the legend and every variable in it', () => {
    const option = optionWith(EVENTS);
    const names = seriesOf(option)
      .filter((entry) => entry.id !== RUN_EVENT_SERIES_ID)
      .map((entry) => entry.name as string);

    expect(legendData(option)).toEqual(names);
    expect(legendData(option)).not.toContain(RUN_EVENT_SERIES_ID);
  });

  it.each([
    ['an empty event list', [] as RunEventSummary[]],
    ['no events at all', undefined],
  ])('adds no annotation series for %s', (_name, events) => {
    const series = seriesOf(optionWith(events));

    expect(series.some((entry) => entry.id === RUN_EVENT_SERIES_ID)).toBe(false);
    for (const entry of series) expect(entry.markLine).toBeUndefined();
  });
});
