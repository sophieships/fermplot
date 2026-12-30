import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import { captureDownloads } from '@/__tests__/downloads';
import {
  type ChartDouble,
  finishRendering,
  liveChart,
  rasterizedChart,
} from '@/__tests__/echarts-core-double';
import type { ApiFetchStub } from '@/__tests__/fetch-stub';
import {
  comparison,
  RUN_A,
  RUN_B,
  renderView,
  series,
  serveCompare,
  serveTreatments,
  stubCompareApi,
} from './compare-view-fixtures';

vi.mock('echarts/core', async (importOriginal) => {
  const { format } = await importOriginal<typeof import('echarts/core')>();
  const { echartsCore } = await import('@/__tests__/echarts-core-double');
  return { ...echartsCore, format };
});

import CompareView from '../compare-view';

let api: ApiFetchStub;

beforeEach(() => {
  api = stubCompareApi();
});

function layers(chart: ChartDouble) {
  return (chart.getOption().series as Record<string, unknown>[]).map(
    ({ type, name, data, symbol }) => ({ type, name, data, symbol })
  );
}

const ofType = (chart: ChartDouble, type: string) =>
  layers(chart).filter((layer) => layer.type === type);

async function openView(search?: string) {
  await renderView(<CompareView />, search);
  await screen.findByRole('img', { name: /^Product Concentration/ });
  await finishRendering();
}

async function exportPng() {
  const downloads = captureDownloads();
  await userEvent.click(screen.getByRole('button', { name: 'Product Concentration panel menu' }));
  await userEvent.click(await screen.findByRole('menuitem', { name: 'Export PNG' }));
  await waitFor(() => expect(downloads).toHaveLength(1));
  expect(atob(String(downloads[0].source).split(',')[1])).toContain('"calculation_version":1');
  return rasterizedChart();
}

it('exports the spread band, individual runs and quality markers a treatment panel shows', async () => {
  const { grouped, search } = serveTreatments(api, [3]);
  const [line] = grouped.treatment_series!;
  line.min[0] = 3.5;
  grouped.series = grouped.runs.map(({ id }, index) =>
    series(id, {
      descriptor: { ...series(id).descriptor, metric_id: RUN_A, unit_id: null },
      qualities: ['good', index === 0 ? 'suspect' : 'good'],
    })
  );
  await openView(search);

  const sd = await exportPng();
  expect(layers(sd)).toEqual(layers(liveChart()));
  expect(ofType(sd, 'line')).toHaveLength(1);
  expect(ofType(sd, 'scatter')).toHaveLength(0);
  expect(ofType(sd, 'custom')).toMatchObject([
    {
      data: [
        [0, expect.closeTo(3.7), expect.closeTo(4.5)],
        [12, 4.6, 5.4],
      ],
    },
  ]);

  await userEvent.click(screen.getByRole('checkbox', { name: 'Individual runs' }));
  await waitFor(() => expect(ofType(liveChart(), 'line')).toHaveLength(4));
  const withMembers = await exportPng();
  expect(layers(withMembers)).toEqual(layers(liveChart()));
  expect(ofType(withMembers, 'line')).toHaveLength(4);
  expect(ofType(withMembers, 'scatter')).toMatchObject([{ data: [[24, 4]] }]);

  await userEvent.click(screen.getByRole('checkbox', { name: 'Individual runs' }));
  await userEvent.click(screen.getByRole('radio', { name: 'Range' }));
  await screen.findByText('Run mean · Range of runs');
  const range = await exportPng();
  expect(layers(range)).toEqual(layers(liveChart()));
  expect(ofType(range, 'line')).toHaveLength(1);
  expect(ofType(range, 'custom')).toMatchObject([{ data: [[0, 3.5, 4.5], expect.anything()] }]);
});

it('exports a zoomed treatment panel at full range on its own axes', async () => {
  const { search } = serveTreatments(api, [3]);
  await openView(search);
  liveChart().dispatchAction({ type: 'dataZoom', start: 25, end: 75 });

  const exported = await exportPng();

  expect(liveChart().zoomWindow()).toMatchObject({ start: 25, end: 75 });
  expect(exported.zoomWindow()).toBeUndefined();
  expect(exported.getOption()).toMatchObject({
    xAxis: [{ min: 0, max: 12, name: 'Elapsed hours' }],
    yAxis: [{ name: 'g/L' }],
  });
  expect(ofType(exported, 'custom')).toHaveLength(1);
});

it('exports individual runs without treatment layers', async () => {
  serveCompare(api, () =>
    comparison([series(RUN_A), series(RUN_B, { qualities: ['good', 'suspect'] })])
  );
  await openView();

  const exported = await exportPng();

  expect(layers(exported)).toEqual(layers(liveChart()));
  expect(ofType(exported, 'line')).toHaveLength(2);
  expect(ofType(exported, 'scatter')).toMatchObject([{ data: [[24, 4]] }]);
  expect(ofType(exported, 'custom')).toHaveLength(0);
});
