import type { LineSeriesOption } from 'echarts/charts';
import { expect, it } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { seriesOf } from '@/__tests__/chart-series';
import { UNSTYLED_CHART_THEME } from '@/lib/chart-theme';
import {
  PAYLOAD_SCHEMA_BUILD,
  RENDERER_PROFILE,
  type SeriesPayload,
  SeriesPayloadSchema,
} from '@/lib/validation/artifacts.schema';
import { artifactChartOption } from '../artifact-chart-option';
import type { RenderOptions } from '../artifact-rendering';
import { renderStoredPayload } from '../render-artifact';

const options: RenderOptions = {
  width: 1024,
  height: 320,
  theme: UNSTYLED_CHART_THEME,
  locale: 'en-US',
  timeZone: 'UTC',
  profile: RENDERER_PROFILE,
};

function lines(payload: SeriesPayload) {
  const result = renderStoredPayload(payload, 'Titer', options, PAYLOAD_SCHEMA_BUILD);
  if (!result.supported) throw new Error(result.reason);
  return seriesOf(artifactChartOption(result.rendering.charts[0], options))
    .filter((line): line is LineSeriesOption => line.type === 'line')
    .map((line) => [line.name, line.itemStyle?.color, line.lineStyle?.type ?? 'solid']);
}

function twelveRunLines(setpoints?: readonly number[]) {
  const payload = SeriesPayloadSchema.parse(artifactFixture('timeseries-v1'));
  const first = payload.series[0];
  const series = Array.from({ length: 12 }, (_, index) => {
    const runId = `00000000-0000-4000-8000-${String(index + 1).padStart(12, '0')}`;
    const setpoint = setpoints?.[index % 4];
    return {
      ...first,
      run_id: runId,
      run_label: `Run ${index + 1}`,
      series_id: `acquisition-v1:${String(index + 1).padStart(64, '0')}`,
      descriptor: {
        ...first.descriptor,
        acquisition: { ...first.descriptor.acquisition, id: runId, run_id: runId },
      },
      ...(setpoint === undefined
        ? {}
        : {
            run_condition: {
              key: `methanol:${setpoint}`,
              label: `Methanol setpoint: ${setpoint} g/L`,
              order: [setpoint],
            },
          }),
    };
  });
  return lines({
    ...payload,
    series,
    discovered_series: series.length,
    original_point_count: first.original_point_count * series.length,
    retained_point_count: first.retained_point_count * series.length,
    runs: series.map(({ run_id }) => ({ ...payload.runs[0], run_id })),
    input_revisions: series.map(({ run_id }) => ({ ...payload.input_revisions[0], run_id })),
  }).map(([, color, dash]) => [color, dash]);
}

it('draws four ordered conditions with three distinct replicate lines each', () => {
  expect(twelveRunLines([10, 0.5, 20, 2])).toEqual([
    ['magenta', 'solid'],
    ['blue', 'solid'],
    ['olive', 'solid'],
    ['green', 'solid'],
    ['magenta', [6, 3]],
    ['blue', [6, 3]],
    ['olive', [6, 3]],
    ['green', [6, 3]],
    ['magenta', [1.5, 2.5]],
    ['blue', [1.5, 2.5]],
    ['olive', [1.5, 2.5]],
    ['green', [1.5, 2.5]],
  ]);
});

it('dashes the curves past the eighth in an earlier payload without conditions', () => {
  expect(twelveRunLines()).toEqual([
    ['blue', 'solid'],
    ['green', 'solid'],
    ['magenta', 'solid'],
    ['olive', 'solid'],
    ['purple', 'solid'],
    ['teal', 'solid'],
    ['navy', 'solid'],
    ['maroon', 'solid'],
    ['blue', [6, 3]],
    ['green', [6, 3]],
    ['magenta', [6, 3]],
    ['olive', [6, 3]],
  ]);
});

it('keeps the capture-order colors of two series from one run in an earlier payload', () => {
  const payload = SeriesPayloadSchema.parse(artifactFixture('timeseries-v1'));
  const [first, second] = payload.series;
  second.run_id = first.run_id;
  second.run_label = first.run_label;
  second.descriptor.acquisition.run_id = first.run_id;

  expect(lines(payload)).toEqual([
    ['Artifact run 0 (1)', 'blue', 'solid'],
    ['Artifact run 0 (2)', 'green', 'solid'],
  ]);
});

it('keeps a replicate dash and gives a second acquisition the next free dash', () => {
  const payload = SeriesPayloadSchema.parse(artifactFixture('timeseries-v1-conditions'));
  const [first, replicate, unconditioned] = payload.series;
  replicate.run_condition = first.run_condition;
  const secondAcquisition = {
    ...first,
    series_id: `acquisition-v1:${'3'.repeat(64)}`,
    descriptor: {
      ...first.descriptor,
      acquisition: { ...first.descriptor.acquisition, id: replicate.descriptor.acquisition.id },
    },
  };
  payload.series = [first, secondAcquisition, replicate, unconditioned];

  expect(lines(payload)).toEqual([
    ['Artifact run 0 (1)', 'blue', 'solid'],
    ['Artifact run 0 (2)', 'blue', [1.5, 2.5]],
    ['Artifact run 1', 'blue', [6, 3]],
    ['Artifact run 2', 'green', 'solid'],
  ]);
});

it('keeps the lines distinct after four acquisitions of a conditioned run', () => {
  const payload = SeriesPayloadSchema.parse(artifactFixture('timeseries-v1-conditions'));
  const [first, ...otherRuns] = payload.series;
  payload.series = [
    first,
    ...Array.from({ length: 4 }, (_, index) => ({
      ...first,
      series_id: `acquisition-v1:${String(index + 4).repeat(64)}`,
      descriptor: {
        ...first.descriptor,
        acquisition: {
          ...first.descriptor.acquisition,
          id: `00000000-0000-4000-8000-00000000000${index + 4}`,
        },
      },
    })),
    ...otherRuns,
  ];
  const acquisitions = lines(payload).slice(0, 5);
  expect(acquisitions.map(([, color]) => color)).toEqual(['blue', 'blue', 'blue', 'blue', 'blue']);
  expect(new Set(acquisitions.map(([, , dash]) => JSON.stringify(dash))).size).toBe(5);
});
