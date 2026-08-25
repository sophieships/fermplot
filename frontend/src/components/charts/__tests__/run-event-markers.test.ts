import { describe, expect, it } from 'vitest';
import type { RunEventSummary } from '@/lib/validation/runs.schema';
import { runEventMarkers, runEventMarkLine } from '../run-event-markers';
import { defaultAxisAssignment } from '../run-time-series-layout';
import { buildRunTimeSeriesOption } from '../run-time-series-option';
import type { RunTimeSeriesSeries } from '../run-time-series-options';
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
  it('places each event at its elapsed hours from the run start', () => {
    expect(runEventMarkers(fourUnitRun, EVENTS, RUN_START)).toEqual([
      { hours: 0, label: 'inoculation' },
      { hours: 2, label: 'feed_start' },
    ]);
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
      { xAxis: 0, name: 'inoculation' },
      { xAxis: 2, name: 'feed_start' },
    ]);
    expect(markLine?.lineStyle).toMatchObject({ color: TEST_CHART_THEME.event, type: 'dashed' });
    expect(markLine?.label).toMatchObject({ color: TEST_CHART_THEME.event });
    expect(markLine?.animation).toBe(false);
  });

  it('draws nothing at all when the run has no markers', () => {
    expect(runEventMarkLine([], TEST_CHART_THEME)).toBeUndefined();
  });
});

function lineSeries(option: ReturnType<typeof buildRunTimeSeriesOption>): RunTimeSeriesSeries[] {
  return option.series as RunTimeSeriesSeries[];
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

  it('hangs the markers on exactly one series', () => {
    const series = lineSeries(optionWith(EVENTS));

    expect(series[0].markLine?.data).toHaveLength(EVENTS.length);
    expect(series.slice(1).every((entry) => entry.markLine === undefined)).toBe(true);
  });

  it('leaves the chart unmarked when the run has no events', () => {
    for (const series of lineSeries(optionWith([]))) expect(series.markLine).toBeUndefined();
    for (const series of lineSeries(optionWith(undefined))) expect(series.markLine).toBeUndefined();
  });
});
