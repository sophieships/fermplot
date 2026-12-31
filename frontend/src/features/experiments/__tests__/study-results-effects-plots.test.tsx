import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { expect, it, vi } from 'vitest';
import { captureDownloads } from '@/__tests__/downloads';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import type { EffectsScreeningFit, ResponseEffects } from '@/lib/api/endpoints/study-results';
import { UNSTYLED_CHART_THEME as theme } from '@/lib/chart-theme';
import { EffectsEvidenceSchema } from '@/lib/validation/effects-evidence.schema';
import { ScreeningResults } from '../components/results-effects-screening';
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

async function plotCsv(container: HTMLElement) {
  const downloads = captureDownloads();
  await userEvent.click(within(container).getByRole('button', { name: 'Export figure' }));
  await userEvent.click(await screen.findByRole('menuitem', { name: 'Export SVG' }));
  await waitFor(() => expect(downloads).toHaveLength(1));
  const svg = await (downloads[0].source as Blob).text();
  const xml = new DOMParser().parseFromString(svg, 'image/svg+xml');
  return (JSON.parse(xml.querySelector('metadata')!.textContent!) as { csv: string }).csv;
}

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
          effect: 0.001,
          abs_effect: 0.001,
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
  const csv = await plotCsv(panel('Titer').getByRole('region', { name: 'Half-normal plot' }));
  expect(csv).toContain('Margin of error');
  expect(csv).toContain('Simultaneous margin of error');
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
  expect(within(table.getByRole('row', { name: /^Feed/ })).getByText('No')).toBeVisible();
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
  const csv = await plotCsv(
    panel('Titer').getByRole('region', { name: 'Raw responses by Temperature' })
  );
  expect(csv).toContain('Flask 4 · Center point');
  expect(await chart('Raw responses by Temperature')).toHaveTextContent('Temperature (°C)');
  expect(await chart('Raw responses by IPTG')).toHaveTextContent('0.1 0.5');
  await userEvent.click(screen.getByRole('radio', { name: 'Titer (log)' }));
  expect(await chart('Raw responses by Temperature', 'Titer (log)')).toHaveTextContent(
    'natural log'
  );
});

it('keeps all setting axes but only fitted cell labels in a retained subset', async () => {
  const [response] = plottedResponses().responses;
  const fit = response.fit!;
  fit.setting_factors = ['Lot', ...fit.factors];
  fit.factor_coding.Lot = { kind: 'categorical' };
  fit.design_points.forEach((point, index) => {
    const lot = index % 2 ? 'Beta' : 'Alpha';
    point.levels.unshift(lot);
    point.coded.unshift(lot);
  });
  const retained = EffectsEvidenceSchema.parse(response);
  const responses = [{ ...response, fit: retained.fit }];
  await renderEffects({ responses });

  expect(await chart('Raw responses by Lot')).toHaveTextContent('Alpha Beta');
  expect(await chart('Raw responses by IPTG')).toHaveTextContent('0.1 0.5');
  const cells = within(panel('Titer').getByRole('table', { name: 'Cell means' }));
  expect(cells.getAllByRole('columnheader').map((column) => column.textContent)).toEqual([
    'Temperature',
    'IPTG',
    'Mean',
    '95% interval',
    'Units',
  ]);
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
  expect(await plotCsv(interaction)).toContain('"Predicted, not run"');
  const svg = within(interaction).getByRole('img');
  expect(svg.querySelectorAll('path[stroke-width="2"][fill="none"]')).toHaveLength(2);
  expect(svg.querySelectorAll('path[stroke-opacity="0.7"]')).toHaveLength(4);
  expect(svg.querySelectorAll('path[fill="white"][stroke="blue"]')).toHaveLength(1);
});

it('draws one marginal mean with an interval per level of each factor', async () => {
  await renderEffects(plottedResponses());

  for (const factor of ['Temperature', 'IPTG']) {
    const svg = await chart(`Main effect of ${factor}`);
    expect(svg).toHaveTextContent('Mean (g/L)');
    expect(svg.querySelectorAll('path[fill="blue"][stroke="blue"]')).toHaveLength(2);
    expect(svg.querySelectorAll('path[stroke-opacity="0.7"]')).toHaveLength(2);
  }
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
      [30, 34, 37],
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

it('gives closely spaced settings and responses different axis labels', async () => {
  const effects = plottedResponses();
  const [dose, surface] = effects.responses;
  const grid = (low: number, high: number) =>
    Array.from({ length: 25 }, (_, index) => low + ((high - low) * index) / 24);
  dose.fit!.factor_coding.Temperature = {
    kind: 'numeric',
    center: '1013.25',
    half_range: '0.2',
    unit: 'mbar',
  };
  dose.fit!.fitted_grid = {
    factors: ['Temperature'],
    axes: [[1013.05, 1013.25, 1013.45]],
    estimates: [2500.1, 2500.3, 2500.2],
  };
  surface.fit!.fitted_grid = {
    factors: ['Temperature', 'IPTG'],
    axes: [grid(1013.05, 1013.45), grid(0, 1)],
    estimates: Array.from({ length: 625 }, (_, index) => 3 + index / 625),
  };
  await renderEffects(effects);

  const labels = (element: Element) =>
    Array.from(element.querySelectorAll('text'), (text) => text.textContent ?? '');
  const response = labels(await chart('Fitted dose curve')).filter((text) => /^2500/.test(text));
  expect(response).toContain('2500.2');
  expect(new Set(response).size).toBe(response.length);
  await userEvent.click(screen.getByRole('radio', { name: 'Titer (log)' }));
  const settings = labels(await chart('Fitted response surface', 'Titer (log)'));
  for (const label of ['1013.05', '1013.15', '1013.25', '1013.35', '1013.45', '0.25', '0.75']) {
    expect(settings).toContain(label);
  }
});

it('tells 25 settings within two parts in 10¹¹ apart and lists the plotted numbers', async () => {
  const effects = plottedResponses();
  const [dose, surface] = effects.responses;
  const settings = Array.from({ length: 25 }, (_, index) => 1 + (1.9e-11 * index) / 24);
  dose.fit!.fitted_grid = {
    factors: ['Temperature'],
    axes: [[30, 34, 37]],
    estimates: [3, 5.12345, null],
  };
  surface.fit!.fitted_grid = {
    factors: ['Temperature', 'IPTG'],
    axes: [settings, [0.1, 0.5]],
    estimates: Array.from({ length: 50 }, (_, index) => 10.0001 + index * 1e-6),
  };
  await renderEffects(effects);

  await chart('Fitted dose curve');
  await userEvent.click(panel('Titer').getByText('Plot data · Titer (g/L)'));
  const curve = within(
    panel('Titer').getByRole('table', { name: 'Fitted Titer by Temperature.' })
  ).getAllByRole('row');
  expect(curve.map((row) => row.textContent)).toEqual([
    'Temperature (°C)Fitted value',
    '303',
    '345.123',
    '37--',
  ]);

  await userEvent.click(screen.getByRole('radio', { name: 'Titer (log)' }));
  const heatmap = await chart('Fitted response surface', 'Titer (log)');
  const axis = Array.from(heatmap.querySelectorAll('text'), (text) => text.textContent ?? '');
  const settingLabels = axis.filter((text) => /^1(\.0{8}\d*)?$/.test(text));
  expect(settingLabels.length).toBeGreaterThan(1);
  expect(new Set(settingLabels).size).toBe(settingLabels.length);

  await userEvent.click(panel('Titer (log)').getByText(/^Plot data/));
  const table = within(
    panel('Titer (log)').getByRole('table', { name: /^Heatmap of fitted Titer/ })
  );
  const headings = table.getAllByRole('columnheader').map((cell) => cell.textContent);
  expect(headings).toHaveLength(26);
  expect(new Set(headings).size).toBe(26);
  const [first, ...others] = within(table.getByRole('row', { name: /^0.1 / })).getAllByRole('cell');
  expect(first).toHaveTextContent(/^10\.0001$/);
  expect(others.at(-1)).not.toHaveTextContent(/^10\.0001$/);
});

it('lists every setting of a grid that repeats coordinates', async () => {
  const error = vi.spyOn(console, 'error');
  const effects = plottedResponses();
  const settings = Array.from({ length: 25 }, (_, index) => 1 + (2e-15 * index) / 24);
  effects.responses[0].fit!.fitted_grid = {
    factors: ['Temperature', 'IPTG'],
    axes: [settings, settings.slice(0, 2)],
    estimates: Array.from({ length: 50 }, (_, index) => index),
  };
  await renderEffects(effects);
  await chart('Fitted response surface');
  await userEvent.click(panel('Titer').getByText(/^Plot data/));
  const table = within(panel('Titer').getByRole('table', { name: /^Heatmap of fitted Titer/ }));
  const [, ...headings] = table.getAllByRole('columnheader').map((cell) => cell.textContent);
  expect(headings).toEqual(settings.map(String));
  expect(new Set(headings).size).toBe(10);
  expect(table.getAllByRole('row')).toHaveLength(3);
  expect(error.mock.calls.flat().join()).not.toContain('same key');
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

it.each([
  ['raw', 10.0005, [-10.0006, 10.0004], [10.0006, 10.0004], ['-10.0006', '10'], ['10.0006', '10']],
  [
    'log',
    1.00005,
    [0.99994, 1.00004],
    [1.00006, 1.00004],
    ['×0.9999', '×1.00004'],
    ['1.00006', '1.00004'],
  ],
] as const)(
  'prints %s screening effects on their side of the margin of error',
  async (scale, me, effects, magnitudes, texts, hovers) => {
    const fit: EffectsScreeningFit = {
      kind: 'exploratory',
      model_version: 15,
      model: 'main_effects',
      scale,
      test_level: 0.05,
      residual_df: 0,
      effect_count: 2,
      pseudo_df: 2 / 3,
      pse: me,
      me,
      sme: 20,
      omitted_interactions: [],
      effects: effects.map((effect, index) => ({
        term: index ? 'Feed' : 'Temperature',
        effect,
        abs_effect: magnitudes[index],
        plotting_position: 1.8 - index,
        beyond_me: !index,
        beyond_sme: false,
      })),
    };
    render(<ScreeningResults fit={fit} />);
    expect(await screen.findByRole('img')).toBeVisible();
    const sign = scale === 'log' ? '×' : '';
    expect(screen.getByRole('list', { name: 'Plot legend' })).toHaveTextContent(
      `Margin of error ${sign}${me}Simultaneous margin of error ${sign}20`
    );
    for (const [index, verdict] of ['Temperature Yes', 'Feed No'].entries()) {
      const [term, beyond] = verdict.split(' ');
      expect(screen.getByRole('row', { name: `${term} ${texts[index]} ${beyond}` })).toBeVisible();
      expect(hover(halfNormalPlot(fit, undefined, theme), index)).toMatch(
        new RegExp(`: ${hovers[index]}( |$)`)
      );
    }
  }
);

it('prints log screening effects as their logs decided against both margins', async () => {
  // Stored ratios: engines disagree on the last digit of `Math.exp`.
  const [me, sme] = [1.2214027581601699, 1.6487212707001282];
  const terms = [
    { term: 'Feed', effect: 0.8187307530779818, abs_effect: me, beyond_me: false },
    { term: 'pH', effect: me, abs_effect: me, beyond_me: false },
    { term: 'Temperature', effect: me, abs_effect: me, beyond_me: true },
    { term: 'IPTG', effect: 0.7408182206817179, abs_effect: 1.3498588075760032, beyond_me: true },
    { term: 'Inducer', effect: sme, abs_effect: sme, beyond_me: true, beyond_sme: true },
    {
      term: 'Aeration',
      effect: 0.5488116360940264,
      abs_effect: 1.8221188003905089,
      beyond_me: true,
      beyond_sme: true,
    },
  ];
  const fit: EffectsScreeningFit = {
    kind: 'exploratory',
    model_version: 15,
    model: 'main_effects',
    scale: 'log',
    test_level: 0.05,
    residual_df: 0,
    effect_count: terms.length,
    pseudo_df: terms.length / 3,
    pse: 1.0512710963760241,
    me,
    sme,
    omitted_interactions: [],
    effects: terms.map((term, index) => ({
      beyond_sme: false,
      ...term,
      plotting_position: index + 0.5,
    })),
  };
  render(<ScreeningResults fit={fit} />);
  expect(await screen.findByRole('img')).toBeVisible();
  expect(screen.getByRole('list', { name: 'Plot legend' })).toHaveTextContent(
    'Margin of error ×1.221403Simultaneous margin of error ×1.649'
  );
  const rows = within(screen.getByRole('table', { name: 'Screening effects' })).getAllByRole('row');
  expect(rows.slice(1).map((row) => row.textContent)).toEqual([
    'Feed×0.8187308No',
    'pH×1.221403No',
    'Temperature×1.221403Yes · Decided before rounding',
    'IPTG×0.7408Yes',
    'Inducer×1.649YesBeyond simultaneous margin of error: Yes · Decided before rounding',
    'Aeration×0.5488Yes',
  ]);
  const plot = halfNormalPlot(fit, undefined, theme);
  expect(hover(plot, 0)).toBe('Feed<br/>Effect magnitude (ratio): 1.221403');
  expect(hover(plot, 2)).toBe(
    'Temperature<br/>Effect magnitude (ratio): 1.221403<br/>Beyond margin of error: Yes · Decided before rounding'
  );
  expect(hover(plot, 4)).toBe(
    'Inducer<br/>Effect magnitude (ratio): 1.649<br/>Beyond simultaneous margin of error: Yes · Decided before rounding'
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
