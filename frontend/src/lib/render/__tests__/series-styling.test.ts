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
