import { ScatterChart } from 'echarts/charts';
import { GridComponent, MarkLineComponent, TooltipComponent } from 'echarts/components';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { describe, expect, it } from 'vitest';
import type { SummaryPlotCondition, SummaryPlotPoint } from '@/lib/api/endpoints/study-results';
import { UNSTYLED_CHART_THEME as theme } from '@/lib/chart-theme';
import { emptyMatrixSelection, summaryParams } from '../hooks/use-study-results';
import { conditionText } from '../lib/factor-unit-label';
import { pointDescription, summaryPlotModel, summaryPlotOption } from '../lib/summary-plot-option';
import { ids, summary } from './study-results-fixtures';

const uuid = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`;
const primary = (value: string): SummaryPlotCondition => ({
  factor_version_id: ids.factorVersion,
  factor_name: 'Feed',
  value_numeric: value,
  value_categorical: null,
  unit_id: ids.unit,
  dimensionless: false,
});
const secondary = (value: string): SummaryPlotCondition => ({
  ...primary('2'),
  factor_version_id: uuid(900),
  factor_name: 'Shift',
  value_numeric: null,
  value_categorical: value,
  unit_id: null,
  dimensionless: true,
});
const options = {
  factor_id: ids.factor,
  second_factor_id: uuid(901),
  condition_kind: 'recorded' as const,
};

function fixture() {
  const base = summary();
  const rows: [string | null, number, string | null, string][] = [
    ['2', 2, 'on', 'A'],
    ['2.0', 4, 'off', 'A'],
    ['10', 8, 'on', 'A'],
    ['2', 10, 'on', 'B'],
    ['2', 14, 'off', 'B'],
    [null, 5, null, 'B'],
  ];
  const points: SummaryPlotPoint[] = rows.map(([x, value, color], index) => ({
    run_id: uuid(index),
    value,
    analysis_run_id: ids.analysisRun,
    analysis_result_id: ids.analysisResult,
    input_manifest_id: ids.manifest,
    primary: x === null ? null : primary(x),
    secondary: color === null ? null : secondary(color),
  }));
  const runs = rows.map(([, , , block], index) => ({
    ...base.runs[0],
    id: uuid(index),
    name: `Run ${index}`,
    block_label: block,
  }));
  const groups = [
    ['A', '2', 3, 2],
    ['A', '10', 8, 1],
    ['B', '2', 12, 2],
  ] as const;
  const response = {
    ...base.responses[0],
    eligible_count: 6,
    members: base.responses[0].members.slice(0, 1),
    response: {
      ...base.responses[0].response,
      objective: 'within_range' as const,
      range_low: '2',
      range_high: '4',
    },
    blocks: ['A', 'B'].map((block_label) => ({ ...base.responses[0].blocks[0], block_label })),
    plot: { points },
    factor: {
      factor_id: ids.factor,
      condition_kind: 'recorded' as const,
      missing_condition_count: 1,
      groups: groups.map(([block_label, value, mean, run_count]) => ({
        ...primary(value),
        block_label,
        statistics: { run_count, minimum: null, median: null, maximum: null, mean },
        roles: [],
      })),
    },
  };
  return { base, response, runs };
}

echarts.use([ScatterChart, GridComponent, MarkLineComponent, TooltipComponent, SVGRenderer]);

function render(
  response: Parameters<typeof summaryPlotModel>[0],
  runs: Parameters<typeof summaryPlotModel>[1]
) {
  const model = summaryPlotModel(response, runs, options, theme);
  const chart = echarts.init(null, undefined, {
    renderer: 'svg',
    ssr: true,
    width: 640,
    height: 260,
  });
  try {
    chart.setOption(summaryPlotOption(model.panels[0], model, response, options, theme));
    return chart.renderToSVGString();
  } finally {
    chart.dispose();
  }
}

describe('Summary plot projection', () => {
  it('identifies each run, second factor and limit in the plotted data', () => {
    const { response, runs } = fixture();
    const model = summaryPlotModel(response, runs, options, theme);
    const chart = summaryPlotOption(model.panels[0], model, response, options, theme);
    expect(chart.series).toMatchObject([
      {
        data: [
          { name: 'Run 0 · Shift: on' },
          { name: 'Run 1 · Shift: off' },
          { name: 'Run 2 · Shift: on' },
        ],
      },
      {
        markLine: {
          data: [
            { name: 'Lower limit', yAxis: 2 },
            { name: 'Upper limit', yAxis: 4 },
          ],
        },
      },
    ]);
  });
  it('renders round numeric ticks on both axes around the data and objective limits', () => {
    const { response, runs } = fixture();
    const [first, second] = response.plot.points;
    const plotted = {
      ...response,
      response: { ...response.response, range_low: '0.5', range_high: '4.0625' },
      blocks: response.blocks.slice(0, 1),
      factor: null,
      plot: {
        points: [
          { ...first, primary: primary('0.006'), value: 1 },
          { ...second, primary: primary('0.0375'), value: 5 },
        ],
      },
    };
    const svg = render(plotted, runs);
    expect(svg).toContain('>0.01</text>');
    expect(svg).toContain('>0.05</text>');
    expect(svg).toContain('>2</text>');
    expect(svg).toContain('>6</text>');
    expect(svg.match(/stroke-dasharray=/g)).toHaveLength(2);
  });

  it('places both limits between readings just outside the range', () => {
    const { response, runs } = fixture();
    const svg = render(
      {
        ...response,
        response: { ...response.response, range_low: '0.012', range_high: '0.018' },
        blocks: response.blocks.slice(0, 1),
        factor: null,
        plot: {
          points: response.plot.points.slice(0, 2).map((point, i) => ({
            ...point,
            primary: primary(String(i + 1)),
            value: [0.011, 0.019][i],
          })),
        },
      },
      runs
    );
    const readings = Array.from(
      svg.matchAll(/<path [^>]*transform="matrix\([^)]*,([\d.]+)\)"[^>]*ecmeta_data_index=/g),
      (match) => Number(match[1])
    );
    const limits = Array.from(
      svg.matchAll(/<path d="M[\d.]+ ([\d.]+)L[^>]*stroke-dasharray=/g),
      (match) => Number(match[1])
    );
    expect(readings).toHaveLength(2);
    expect(limits).toHaveLength(2);
    expect(readings[0]).toBeGreaterThan(limits[0]);
    expect(limits[0]).toBeGreaterThan(limits[1]);
    expect(limits[1]).toBeGreaterThan(readings[1]);
  });

  it('gives every tick its own label when runs differ by less than four figures show', () => {
    const { response, runs } = fixture();
    const plotted = {
      ...response,
      response: { ...response.response, objective: 'maximize' as const },
      blocks: response.blocks.slice(0, 1),
      factor: null,
      plot: {
        points: response.plot.points.slice(0, 2).map((point, index) => ({
          ...point,
          primary: primary(['1500.1', '1500.4'][index]),
          value: [1013.1, 1013.45][index],
        })),
      },
    };
    const labels = Array.from(
      render(plotted, runs).matchAll(/<text[^>]*>(1[05][\d.]+)<\/text>/g),
      ([, label]) => label
    );
    expect(labels).toEqual(expect.arrayContaining(['1013', '1013.2', '1013.4', '1013.6']));
    expect(labels).toEqual(expect.arrayContaining(['1500.1', '1500.2', '1500.3', '1500.4']));
    expect(new Set(labels).size).toBe(labels.length);
  });

  it('prints hover values on the side of a decimal range that the counts put them', () => {
    const { response, runs } = fixture();
    const values = [9.9996, 10, 12.3456];
    const plotted = {
      ...response,
      response: {
        ...response.response,
        range_low: '10',
        range_high: '12.3456',
      },
      blocks: response.blocks.slice(0, 1),
      members: [],
      plot: {
        points: values.map((value, index) => ({ ...response.plot.points[index], value })),
      },
      factor: {
        ...response.factor,
        groups: [
          {
            ...response.factor.groups[0],
            statistics: { ...response.factor.groups[0].statistics, mean: 9.99979 },
          },
        ],
      },
    };
    const model = summaryPlotModel(plotted, runs, options, theme);
    const hover = (name: string, dataIndex: number) => {
      const { series } = summaryPlotOption(model.panels[0], model, plotted, options, theme);
      const found = [series].flat().find((entry) => entry?.name === name);
      const formatter = found?.tooltip?.formatter;
      if (typeof formatter !== 'function') throw new Error(`No hover text for ${name}`);
      return formatter({ dataIndex } as never, '');
    };
    expect(values.map((_, index) => hover('Eligible runs', index))).toEqual([
      expect.stringContaining('9.9996 frozen g/L (exact 9.9996)'),
      expect.stringContaining('10 frozen g/L (exact 10)'),
      expect.stringContaining('12.3456 frozen g/L (exact 12.3456)'),
    ]);
    expect(hover('Level mean (all second-factor levels)', 0)).toContain('9.9998 frozen g/L');
  });

  it('prints hover values on the side of the target that their ranks put them', () => {
    const { response, runs } = fixture();
    const values = [5, 4.99998, 5.00003];
    const plotted = {
      ...response,
      response: { ...response.response, objective: 'target' as const, target_value: '5' },
      blocks: response.blocks.slice(0, 1),
      members: [],
      plot: {
        points: values.map((value, index) => ({ ...response.plot.points[index], value })),
      },
    };
    const model = summaryPlotModel(plotted, runs, options, theme);
    const printed = model.panels[0].points.map(
      (datum) => pointDescription(datum, plotted, options, model)[1]
    );
    expect(printed).toEqual([
      expect.stringContaining(': 5 frozen g/L (exact 5)'),
      expect.stringContaining(': 4.99998 frozen g/L (exact 4.99998)'),
      expect.stringContaining(': 5.00003 frozen g/L (exact 5.00003)'),
    ]);
  });

  it('labels a point with an unfamiliar sample role', () => {
    const { response, runs } = fixture();
    Reflect.set(runs[0], 'sample_role', '__proto__');
    const model = summaryPlotModel(response, runs, options, theme);
    const datum = model.panels
      .flatMap((panel) => panel.points)
      .find((point) => point.run.name === 'Run 0')!;

    expect(pointDescription(datum, response, options, model)).toContain('Unknown role · A');
  });

  it('plots the complete payload beyond the member page and preserves exact values and pins', () => {
    const { response, runs } = fixture();
    const points = Array.from({ length: 61 }, (_, index) => ({
      ...response.plot.points[0],
      run_id: uuid(index),
      value: index + 0.125,
    }));
    const contexts = points.map((point) => ({ ...runs[0], id: point.run_id }));
    const model = summaryPlotModel({ ...response, plot: { points } }, contexts, options, theme);
    const drawn = model.panels.flatMap((panel) => panel.points);
    expect(drawn).toHaveLength(61);
    expect(new Set(drawn.map((datum) => datum.point.run_id)).size).toBe(61);
    expect(drawn.map((datum) => datum.point)).toEqual(points);
    expect(response.members).toHaveLength(1);
  });

  it('orders numeric colour levels by value, with runs that lack one last', () => {
    const { response, runs } = fixture();
    const temperatures = ['37', '5', null, '30', '5', '37'];
    const points = response.plot.points.map((point, index) => {
      const value = temperatures[index];
      return {
        ...point,
        secondary:
          value === null
            ? null
            : { ...secondary(''), value_numeric: value, value_categorical: null },
      };
    });
    const model = summaryPlotModel({ ...response, plot: { points } }, runs, options, theme);
    expect(model.levels.map((level) => level.label)).toEqual([
      'Shift: 5',
      'Shift: 30',
      'Shift: 37',
      'No recorded value for second factor',
    ]);
  });

  it('keeps numeric positions, block means, both colour levels, missing strips and authored bounds', () => {
    const { response, runs } = fixture();
    const model = summaryPlotModel(response, runs, options, theme);
    const regular = model.panels.filter((panel) => !panel.missing);
    expect(
      regular.map((panel) => [panel.block, panel.means.map((group) => group.statistics.mean)])
    ).toEqual([
      ['A', [3, 8]],
      ['B', [12]],
    ]);
    expect(regular[0].points.map((point) => point.x)).toEqual([2, 2, 10]);
    expect(
      regular.every((panel) => new Set(panel.points.map((point) => point.level.key)).size === 2)
    ).toBe(true);
    expect(regular[0].xExtent).toEqual(regular[1].xExtent);
    expect(model.panels.flatMap((panel) => panel.points)).toHaveLength(6);
    const missing = model.panels.find((panel) => panel.missing && panel.block === 'B')!;
    expect(missing.points[0].x).toBe('No recorded value');
    expect(missing.numeric).toBe(false);
    expect(model.missingSecondary).toBe(1);
    expect(
      model.levels.some((level) => level.label === 'No recorded value for second factor')
    ).toBe(true);
    for (const panel of model.panels) {
      const option = summaryPlotOption(panel, model, response, options, theme);
      expect(option.yAxis).toMatchObject({
        type: 'value',
        scale: true,
        min: 0,
        max: 20,
        interval: 5,
      });
      expect(option.series).toMatchObject([
        {},
        {
          name: 'Level mean (all second-factor levels)',
          markLine: { data: [{ yAxis: 2 }, { yAxis: 4 }] },
        },
      ]);
    }
  });

  it('uses stable horizontal pixel offsets across colours without changing raw numeric precision', () => {
    const { response, runs } = fixture();
    response.plot.points[1] = { ...response.plot.points[1], value: 2 };
    const a = summaryPlotModel(response, runs, options, theme);
    const b = summaryPlotModel(
      { ...response, plot: { points: [...response.plot.points].reverse() }, members: [] },
      runs,
      options,
      theme
    );
    const offsets = (model: typeof a) =>
      Object.fromEntries(
        model.panels.flatMap((panel) =>
          panel.points.map((datum) => [datum.point.run_id, datum.offset])
        )
      );
    expect(offsets(a)).toEqual(offsets(b));
    expect(a.panels[0].points.slice(0, 2).map((datum) => datum.offset)).toEqual([-2, 2]);
    expect(a.panels[0].points[1].point.primary!.value_numeric).toBe('2.0');
    expect(summaryPlotOption(a.panels[0], a, response, options, theme).series).toMatchObject([
      {
        data: [
          { value: [2, 2], symbolOffset: [-2, 0] },
          { value: [2, 2], symbolOffset: [2, 0] },
          { value: [10, 8], symbolOffset: [0, 0] },
        ],
      },
      {},
    ]);
  });

  it('separates incompatible versions and categorical columns and never invents objective limits', () => {
    const { response, runs } = fixture();
    response.plot.points[0].primary = { ...secondary('Early'), factor_version_id: uuid(902) };
    const model = summaryPlotModel(
      { ...response, response: { ...response.response, objective: 'maximize' } },
      runs,
      options,
      theme
    );
    expect(model.panels.filter((panel) => !panel.missing)).toHaveLength(4);
    const categorical = model.panels.find((panel) => !panel.numeric && !panel.missing)!;
    expect(categorical.categories).toEqual(['Early']);
    expect(summaryPlotOption(categorical, model, response, options, theme).xAxis).toMatchObject({
      type: 'category',
      data: ['Early'],
    });
    expect(model.bounds).toEqual([]);
  });

  it('labels factor units from the catalogue without changing values or retained response units', () => {
    const { response, runs } = fixture();
    response.plot.points[0].secondary = {
      ...primary('0.25'),
      factor_name: 'IPTG',
      unit_id: uuid(905),
    };
    const units = { [ids.unit]: '°C', [uuid(905)]: 'mM' };
    const model = summaryPlotModel(response, runs, options, theme, units);
    expect(model.panels[0].unitLabel).toBe('°C');
    expect(model.levels.some((level) => level.label === 'IPTG: 0.25 mM')).toBe(true);
    expect(conditionText(response.plot.points[0].primary, 'planned', units)).toBe('Feed: 2 °C');
    const description = pointDescription(model.panels[0].points[0], response, options, model).join(
      ' · '
    );
    expect(description).toContain('Feed: 2 °C');
    expect(description).toContain('IPTG: 0.25 mM');
    expect(description).toContain('frozen g/L');
    expect(model.panels[0].points[0].point).toEqual(response.plot.points[0]);
    expect(conditionText(primary('2'), 'planned')).toBe('Feed: 2 Unit label unavailable');
    expect(
      conditionText({ ...primary('2'), dimensionless: true, unit_id: null }, 'planned', units)
    ).toBe('Feed: 2');
    expect(conditionText(secondary('on'), 'planned', units)).toBe('Shift: on');
  });

  it('adds only Summary second-factor selection and explicit source to the cohort whitelist', () => {
    const selected = {
      ...emptyMatrixSelection(10),
      offset: 50,
      conditionKind: 'planned' as const,
      factorVersionIds: [ids.factorVersion],
      groupBy: 'treatment' as const,
      sort: { kind: 'response' as const, response_id: ids.response, direction: 'desc' as const },
      valueFilter: {
        kind: 'response' as const,
        response_id: ids.response,
        operator: 'gt' as const,
        value: '2',
      },
    };
    expect(
      summaryParams(selected, {
        factorId: ids.factor,
        conditionKind: 'recorded',
        secondFactorId: uuid(901),
      })
    ).toEqual({
      limit: 10,
      offset: 50,
      factor_id: ids.factor,
      condition_kind: 'recorded',
      second_factor_id: uuid(901),
    });
    expect(summaryParams(selected, null)).toEqual({ limit: 10, offset: 50 });
  });
});
