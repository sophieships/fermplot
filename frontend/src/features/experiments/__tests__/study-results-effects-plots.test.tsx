import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { expect, it, vi } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import type { ResponseEffects } from '@/lib/api/endpoints/study-results';
import { UNSTYLED_CHART_THEME as theme } from '@/lib/chart-theme';
import { EffectsEvidenceSchema } from '@/lib/validation/effects-evidence.schema';
import { type EffectsPlot, halfNormalPlot, interactionPlots } from '../lib/effects-plot-option';
import { renderEffects } from './study-results-harness';

vi.mock('@/components/charts/echart', () => ({
  EChart: ({ option }: { option: echarts.EChartsCoreOption }) => {
    echarts.use([SVGRenderer]);
    const chart = echarts.init(null, undefined, {
      renderer: 'svg',
      ssr: true,
      width: 520,
      height: 240,
    });
    try {
      chart.setOption(option);
      return <div dangerouslySetInnerHTML={{ __html: chart.renderToSVGString() }} />;
    } finally {
      chart.dispose();
    }
  },
}));

const panel = (response: string) =>
  within(screen.getByRole('region', { name: `Effects of ${response}` }));
const chart = async (heading: string, response = 'Titer') =>
  within(await panel(response).findByRole('region', { name: heading })).getByRole('img');

function plottedResponses() {
  const effects = structuredClone(effectsPayload);
  effects.responses = effects.responses.slice(0, 2);
  return effects;
}

it('renders the retained exploratory fit with both plot margins and a marked effect', async () => {
  const response: ResponseEffects = {
    ...effectsPayload.responses[0],
    choices: [],
    fit: {
      kind: 'exploratory',
      model_version: 15,
      model: 'main_effects',
      scale: 'raw',
      test_level: 0.05,
      residual_df: 0,
      effect_count: 7,
      pseudo_df: 7 / 3,
      pse: 0.0015,
      me: 0.00564,
      sme: 0.01352,
      omitted_interactions: [],
      effects: [
        {
          term: 'Feed',
          effect: 0.0056398,
          abs_effect: 0.0056398,
          plotting_position: 0.09,
          beyond_me: false,
          beyond_sme: false,
        },
        {
          term: 'Temperature',
          effect: -0.016,
          abs_effect: 0.016,
          plotting_position: 1.8,
          beyond_me: true,
          beyond_sme: true,
        },
      ],
    },
  };
  const retained = EffectsEvidenceSchema.parse(response);

  const responses = [{ ...response, fit: retained.fit }, effectsPayload.responses[1]];
  await renderEffects({ responses });

  expect(screen.getByText('Exploratory screening')).toBeVisible();
  expect(
    panel('Titer').getByRole('heading', {
      name: 'Exploratory: noise estimated from the effects',
    })
  ).toBeVisible();
  const svg = await chart('Half-normal plot');
  expect(svg.querySelectorAll('path[fill="blue"]')).toHaveLength(2);
  const margin = svg.querySelector('path[stroke="green"]');
  const simultaneous = svg.querySelector('path[stroke="magenta"]');
  expect(margin).toBeInTheDocument();
  expect(simultaneous).toBeInTheDocument();
  expect(margin?.getAttribute('d')).not.toEqual(simultaneous?.getAttribute('d'));
  expect(panel('Titer').getByText('Margin of error 0.00564 g/L')).toBeVisible();
  expect(panel('Titer').getByText('Simultaneous margin of error 0.01352 g/L')).toBeVisible();
  const table = within(panel('Titer').getByRole('table', { name: 'Screening effects' }));
  expect(table.getAllByRole('columnheader').map((column) => column.textContent)).toEqual([
    'Term',
    'Effect',
    'Beyond margin of error',
  ]);
  expect(within(table.getByRole('row', { name: /^Temperature/ })).getByText('Yes')).toBeVisible();
  expect(table.getByRole('row', { name: /^Feed 0\.0056398 .*No$/ })).toBeVisible();
  if (!retained.fit || !('kind' in retained.fit)) throw new Error('Expected a screening fit');
  expect(hover(halfNormalPlot(retained.fit, 'g/L', theme))).toContain('(g/L): 0.0056398');
});

it('draws every fitted unit on each factor axis, offsets ties, and marks the center point and log scale', async () => {
  const effects = plottedResponses();
  const fit = effects.responses[0].fit!;
  fit.design_points[3].center = true;
  fit.units[1].response = 4.1;

  await renderEffects(effects);

  for (const factor of ['Temperature', 'IPTG']) {
    const svg = await chart(`Raw responses by ${factor}`);
    expect(svg).toHaveAccessibleName(/16 fitted units, 1 center point/);
    const dots = [...svg.querySelectorAll('path[fill="blue"]')];
    expect(dots).toHaveLength(15);
    expect(dots[0].getAttribute('transform')).not.toBe(dots[1].getAttribute('transform'));
    expect(svg.querySelectorAll('path[fill="green"]')).toHaveLength(1);
  }
  expect(await chart('Raw responses by Temperature')).toHaveTextContent('Temperature (°C)');
  expect(await chart('Raw responses by IPTG')).toHaveTextContent('0.1 0.5');
  await userEvent.click(screen.getByRole('radio', { name: 'Titer (log)' }));
  expect(await chart('Raw responses by Temperature', 'Titer (log)')).toHaveTextContent(
    'natural log'
  );
});

it('draws a line per second-factor level with intervals and a hollow predicted point', async () => {
  const effects = plottedResponses();
  const fit = effects.responses[0].fit!;
  fit.factor_coding.Temperature = {
    kind: 'numeric',
    center: '33.5',
    half_range: '3.5',
    unit: '°C',
  };
  Object.assign(fit.cells[2], { run: false, units: 0 });
  fit.interaction_means = [{ factors: ['Temperature', 'IPTG'], cells: fit.cells }];
  fit.cells = [];

  await renderEffects(effects);

  const interaction = await panel('Titer').findByRole('region', {
    name: 'Temperature × IPTG interaction',
  });
  expect(within(interaction).getByText('IPTG 0.1')).toBeVisible();
  expect(within(interaction).getByText('IPTG 0.5')).toBeVisible();
  expect(within(interaction).getByText('Predicted, not run')).toBeVisible();
  const svg = within(interaction).getByRole('img');
  expect(svg.querySelectorAll('path[stroke-width="2"][fill="none"]')).toHaveLength(2);
  expect(svg.querySelectorAll('path[stroke-opacity="0.7"]')).toHaveLength(4);
  expect(svg.querySelectorAll('path[fill="white"][stroke="blue"]')).toHaveLength(1);
});

it('shows a fitted dose curve and response surface from the retained prediction grids', async () => {
  const effects = plottedResponses();
  const [dose, surface] = effects.responses;
  dose.fit!.fitted_grid = {
    factors: ['Temperature'],
    axes: [[30, 34, 37]],
    estimates: [3, 5, 4],
  };
  surface.fit!.fitted_grid = {
    factors: ['Temperature', 'IPTG'],
    axes: [
      [30.001, 30.002, 30.003],
      [0.1, 0.5],
    ],
    estimates: [3, 5, 4, null, 6, 3],
  };

  await renderEffects(effects);

  const curve = await chart('Fitted dose curve');
  expect(curve).toHaveTextContent('Temperature (°C)');
  expect(curve.querySelector('path[stroke="blue"][stroke-width="2"]')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('radio', { name: 'Titer (log)' }));
  const heatmap = await chart('Fitted response surface', 'Titer (log)');
  expect(heatmap).toHaveTextContent('Temperature (°C)');
  expect(heatmap).toHaveTextContent('30.001');
  expect(heatmap).toHaveTextContent('IPTG');
});

it('marks isolated supported endpoints without drawing across an unsupported gap', async () => {
  const effects = plottedResponses();
  effects.responses[0].fit!.fitted_grid = {
    factors: ['Temperature'],
    axes: [[30, 34, 37]],
    estimates: [3, null, 4],
  };
  await renderEffects(effects);
  const curve = await chart('Fitted dose curve');
  expect(curve.querySelectorAll('path[fill="blue"]')).toHaveLength(2);
  for (const line of curve.querySelectorAll('path[stroke="blue"]')) {
    expect(line.getAttribute('d')).not.toMatch(/[LC]/);
  }
});

function hover({ option }: EffectsPlot, index = 0) {
  const formatter = [option.series].flat()[0]?.tooltip?.formatter;
  if (typeof formatter !== 'function') throw new Error('Expected hover text');
  return formatter({ dataIndex: index } as never, '');
}

it('prints an interaction mean inside its interval on hover', () => {
  const fit = structuredClone(effectsPayload.responses[0].fit!);
  fit.cells[0] = { ...fit.cells[0], estimate: 10.0002, low: 10.0001, high: 10.0003 };
  const [plot] = interactionPlots(fit, 'g/L', theme);
  expect(hover(plot)).toContain(
    'Mean: 10.0002 g/L<br/>95% interval: 10.0001 g/L to 10.0003 g/L<br/>'
  );
});

it('keeps plots collapsed when there are more than three responses and opens them independently', async () => {
  await renderEffects(effectsPayload);

  expect(screen.queryByRole('img')).toBeNull();
  await userEvent.click(panel('Titer').getByText('Plots'));
  expect(
    await panel('Titer').findByRole('heading', { name: 'Raw responses by Temperature' })
  ).toBeVisible();
  await userEvent.click(screen.getByRole('radio', { name: 'Titer (log)' }));
  expect(panel('Titer (log)').queryByRole('img')).toBeNull();
});
