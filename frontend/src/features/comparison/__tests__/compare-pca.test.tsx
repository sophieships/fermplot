import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { expect, it, vi } from 'vitest';
import { chooseOption } from '@/__tests__/select-option';
import type { PcaRequest, PcaResponse } from '@/lib/api/endpoints/runs';
import CompareView from '../compare-view';
import { PcaResults } from '../components/pca-results';
import { pcaCsv } from '../lib/pca';
import { RUN_A, RUN_B, renderView, stubCompareApi } from './compare-view-fixtures';

vi.mock('@/components/charts/echart', () => ({
  EChart: ({
    option,
    onEvents,
  }: {
    option: echarts.EChartsCoreOption;
    onEvents?: { click: (data: { dataIndex: number }) => void };
  }) => {
    echarts.use([SVGRenderer]);
    const container = document.createElement('div');
    const chart = echarts.init(container, undefined, {
      renderer: 'svg',
      width: 480,
      height: 480,
    });
    try {
      chart.setOption({ ...option, animation: false });
      chart.dispatchAction({ type: 'showTip', seriesIndex: 0, dataIndex: 0 });
      return (
        <>
          <div dangerouslySetInnerHTML={{ __html: container.innerHTML }} />
          {onEvents?.click && (
            <button type="button" onClick={() => onEvents.click({ dataIndex: 2 })}>
              Third point
            </button>
          )}
        </>
      );
    } finally {
      chart.dispose();
    }
  },
}));

const RUN_C = 'cccccccc-cccc-cccc-cccc-cccccccccccc';
const ids = [RUN_A, RUN_B, RUN_C];
const run_ids = [...ids, 'dddddddd-dddd-dddd-dddd-dddddddddddd'];
const variables = ['result:titer', 'mean:temp'];
const fit: NonNullable<PcaResponse['fit']> = {
  run_ids: ids,
  variables,
  scores: [
    [-1, -1],
    [-1, 1],
    [2, 0],
  ],
  loadings: [
    [1, 0],
    [0, 1],
  ],
  residual_distances: [0, 0, 0],
  distance_terms: [
    [1, 1],
    [1, 1],
    [4, 0],
  ],
  means: [5, 25],
  scales: [1, 1],
  values: [
    [4, 24],
    [4, 26],
    [7, 25],
  ],
  projected_differences: [
    [-1, -1],
    [-1, 1],
    [2, 0],
  ],
  explained: [0.75, 0.25],
};
function reply(request: PcaRequest): PcaResponse {
  const gaps = request.variables?.length
    ? [{ run_id: run_ids[3], variable: variables[0], reason: 'stale' }]
    : [];
  return {
    request,
    fingerprint: 'a'.repeat(64),
    calculation_version: 'comparison-1/pca-2',
    catalog_fingerprint: 'c'.repeat(64),
    input_revisions: run_ids.map((run_id) => ({ run_id, data_revision: '3' })),
    runs: { [RUN_A]: 'Alpha', [RUN_B]: 'Beta', [RUN_C]: 'Gamma', [run_ids[3]]: 'Delta' },
    options: {
      'result:titer': { label: 'Result · Titer', unit: 'g/L' },
      'mean:temp': { label: 'Mean · Temperature', unit: '°C' },
      feed: {
        label: 'Planned · Feed',
        numeric: false,
        levels: { [RUN_A]: 'Low', [RUN_B]: 'High' },
      },
    },
    gaps,
    fit: request.missing === 'drop_runs' ? fit : null,
    message: null,
  };
}

it('reviews exclusions, renders both plots, colors by condition and inspects a run in its units', async () => {
  const api = stubCompareApi();
  const user = userEvent.setup();
  const open = vi.spyOn(window, 'open').mockReturnValue(null);
  const url = '/api/runs/compare/pca';
  api.on('post', url, ({ body }) => reply(body as PcaRequest));
  await renderView(<CompareView />, `runs=${run_ids.join(',')}`);
  await user.click(await screen.findByRole('button', { name: 'Run similarity (PCA)' }));
  await user.click(await screen.findByRole('checkbox', { name: 'Result · Titer (g/L)' }));
  await user.click(screen.getByRole('checkbox', { name: 'Mean · Temperature (°C)' }));
  await user.click(screen.getByText('Calculate PCA'));
  expect(await screen.findByText(/Delta · Result · Titer — stale/)).toBeVisible();
  expect(screen.queryByText('Run scores')).toBeNull();
  await chooseOption(
    screen.getByRole('combobox', { name: 'Missing values' }),
    'Drop incomplete runs',
    user
  );
  await user.click(screen.getByText('Calculate PCA'));
  expect(await screen.findByText(/Dropped runs · Delta/)).toBeVisible();
  expect(api.requestsTo('post', url).at(-1)?.body).toEqual({
    run_ids,
    variables,
    scaling: 'unit_variance',
    missing: 'drop_runs',
  });
  const results = within(screen.getByRole('region', { name: 'PCA results' }));
  expect(results.getByText(/cannot establish cause/)).toBeVisible();
  expect(results.getByText(/3 runs · 2 variables · Unit variance/)).toBeVisible();
  expect(results.queryByRole('note')).toBeNull();
  expect(results.getByText('PC1 -1 · PC2 -1').parentElement).toHaveTextContent('Alpha');
  expect(results.getByText('PC1 1 · PC2 0').parentElement).toHaveTextContent(
    'Result · Titer (g/L)'
  );
  expect(results.getByText('Gamma')).toBeInTheDocument();
  expect(results.getByText(/1 · Result · Titer/, { selector: 'text' })).toBeInTheDocument();
  expect(results.getAllByText('PC1 (75%)', { selector: 'text' })).toHaveLength(2);
  await chooseOption(results.getByLabelText('Color by condition'), 'Planned · Feed', user);
  const legend = results.getByRole('list', { name: 'Condition legend' });
  expect(legend).toHaveTextContent(/Low.*High.*Missing/);
  await user.click(results.getByText('Third point'));
  expect(open).not.toHaveBeenCalled();
  open.mockRestore();
  expect(results.getByRole('link', { name: 'Open run' })).toHaveAttribute('href', `/runs/${RUN_C}`);
  expect(within(results.getAllByRole('row')[1]).getByText('7 g/L')).toBeVisible();
  await chooseOption(screen.getByRole('combobox', { name: 'Scaling' }), 'Center only', user);
  expect(screen.queryByText('Run scores')).toBeNull();
  await user.click(screen.getByText('Calculate PCA'));
  expect(await screen.findByRole('note')).toHaveTextContent('Units differ');
});

it('exports the fitted rows and keeps dropped cells and version pins in the metadata', () => {
  const data = reply({ run_ids, variables, missing: 'drop_runs' });
  const [meta, header, ...rows] = pcaCsv(data, fit, 'feed').split('\n');
  expect(meta).toContain(data.fingerprint);
  expect(meta).toContain('stale');
  expect(header).toContain('Planned · Feed');
  expect(rows).toHaveLength(6);
  expect(rows[0]).toContain('Alpha,-1,-1,Low,result:titer,Result · Titer,g/L,4,5,1,-1,1,1,0');
});

it('identifies a run at the plot center separated only along PC3', async () => {
  const data = reply({ run_ids, variables: [...variables, 'feed'], scaling: 'center' });
  data.options.feed = { label: 'Planned · Feed', unit: 'mL' };
  const scores: typeof fit.scores = [
    [4, 2],
    [-4, 2],
    [0, -4],
    [0, 0],
  ];
  const result = {
    run_ids,
    variables: [...variables, 'feed'],
    scores,
    loadings: [
      [1, 0],
      [0, 1],
      [0, 0],
    ],
    distance_terms: scores.map(([x, y]) => [x * x, y * y, 0]),
    residual_distances: [1, 1, 1, 3],
    means: [5, 25, 2],
    scales: [1, 1, 1],
    values: scores.map(([x, y], i) => [5 + x, 25 + y, i === 3 ? 5 : 1]),
    projected_differences: scores.map(([x, y]) => [x, y, 0]),
    explained: [32 / 68, 24 / 68, 12 / 68],
  } satisfies typeof fit;
  await renderView(<PcaResults data={{ ...data, fit: result, gaps: [] }} fit={result} />);
  expect(screen.getByText(/PC1 and PC2 show 82.35%/)).toHaveTextContent('17.65% is outside');
  await userEvent.click(screen.getByRole('button', { name: 'Delta' }));
  expect(screen.getByText(/Largest distance outside/)).toHaveTextContent(
    'Delta 3 · Average 1.5 · Selected run 3'
  );
  expect(screen.getByRole('link', { name: 'Open run' })).toHaveAttribute(
    'href',
    `/runs/${run_ids[3]}`
  );
});
