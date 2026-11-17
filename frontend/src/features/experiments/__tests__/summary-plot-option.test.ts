import { describe, expect, it } from 'vitest';
import { UNSTYLED_CHART_THEME as theme } from '@/lib/chart-theme';
import {
  PreparedSummarySchema,
  type SummaryPlotCondition,
  type SummaryPlotPoint,
} from '@/lib/validation/study-summary.schema';
import { emptyMatrixSelection, summaryParams } from '../hooks/use-study-results';
import {
  conditionText,
  pointDescription,
  summaryPlotModel,
  summaryPlotOption,
} from '../lib/summary-plot-option';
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

describe('Summary plot projection', () => {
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
      'Shift: 5 dimensionless',
      'Shift: 30 dimensionless',
      'Shift: 37 dimensionless',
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
    expect(regular[0].xDomain).toEqual(regular[1].xDomain);
    expect(regular[0].xDomain![0]).toBeGreaterThan(0);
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
        min: model.yDomain![0],
        max: model.yDomain![1],
      });
      expect(option.series).toMatchObject([
        {},
        {
          name: 'Level mean (all second-factor levels)',
          markLine: { data: [{ yAxis: 2 }, { yAxis: 4 }] },
        },
      ]);
    }
    expect(model.yDomain![0]).toBeLessThan(2);
    expect(model.yDomain![1]).toBeGreaterThan(14);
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

  it('validates new strict wire fields without injecting absent historical fields', () => {
    const old = summary();
    const historical = PreparedSummarySchema.parse(old);
    expect(historical.options).not.toHaveProperty('second_factor_id');
    expect(historical.responses[0]).not.toHaveProperty('plot');
    const { response, runs } = fixture();
    const current = { ...old, runs, options, responses: [response] };
    expect(PreparedSummarySchema.parse(current).responses[0].plot!.points).toHaveLength(6);
    expect(
      PreparedSummarySchema.safeParse({
        ...current,
        responses: [
          { ...response, plot: { points: [{ ...response.plot.points[0], value: Infinity }] } },
        ],
      }).success
    ).toBe(false);
    expect(
      PreparedSummarySchema.safeParse({ ...current, options: { ...options, invented: true } })
        .success
    ).toBe(false);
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
    expect(model.panels[0].identity).toContain(ids.unit);
    expect(model.levels.some((level) => level.label === 'IPTG: 0.25 mM')).toBe(true);
    expect(conditionText(response.plot.points[0].primary, 'planned', units)).toBe('Feed: 2 °C');
    const description = pointDescription(model.panels[0].points[0], response, options, units).join(
      ' · '
    );
    expect(description).toContain('Feed: 2 °C');
    expect(description).toContain('IPTG: 0.25 mM');
    expect(description).toContain('frozen g/L');
    expect(model.panels[0].points[0].point).toEqual(response.plot.points[0]);
    expect(conditionText(primary('2'), 'planned')).toBe('Feed: 2 Unit label unavailable');
    expect(
      conditionText({ ...primary('2'), dimensionless: true, unit_id: null }, 'planned', units)
    ).toBe('Feed: 2 dimensionless');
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
