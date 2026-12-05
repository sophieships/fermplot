import type { LineSeriesOption } from 'echarts/charts';
import { expect, it } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { seriesOf } from '@/__tests__/chart-series';
import { UNSTYLED_CHART_THEME } from '@/lib/chart-theme';
import {
  RENDERER_PROFILE,
  type SeriesPayload,
  SeriesPayloadSchema,
} from '@/lib/validation/artifacts.schema';
import { artifactChartOption } from '../artifact-chart-option';
import type { RenderOptions } from '../artifact-rendering';
import { renderArtifact } from '../render-artifact';

const options: RenderOptions = {
  width: 1024,
  height: 320,
  theme: UNSTYLED_CHART_THEME,
  locale: 'en-US',
  timeZone: 'UTC',
  profile: RENDERER_PROFILE,
};

function lines(payload: SeriesPayload) {
  const [chart] = renderArtifact(payload, 'Titer', options).charts;
  return seriesOf(artifactChartOption(chart, options))
    .filter((line): line is LineSeriesOption => line.type === 'line')
    .map((line) => [line.name, line.itemStyle?.color, line.lineStyle?.type ?? 'solid']);
}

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
