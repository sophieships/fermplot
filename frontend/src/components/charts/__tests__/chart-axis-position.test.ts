import { describe, expect, it } from 'vitest';
import { buildMetricPanelOption, PANEL_WIDTH } from '../metric-panel-option';
import { buildRunTimeSeriesOption } from '../run-time-series-option';
import { defaultAxisAssignment } from './fixtures/axis-assignment';
import { TEST_CHART_THEME } from './fixtures/chart-theme';
import { fourUnitRun } from './fixtures/synthetic-runs';

describe('axis positions when the time range crosses zero', () => {
  it('keeps both axes at the plot edges in an induction-aligned metric panel', () => {
    const option = buildMetricPanelOption({
      metricName: 'Base flow',
      unit: 'mmol/L',
      points: [
        [-40, -2],
        [80, 4],
      ],
      flaggedPoints: [],
      events: [{ hours: 0, label: 'Induction' }],
      productionBand: null,
      xDomain: [-40, 80],
      plotWidthPx: PANEL_WIDTH,
      xMode: 'relative',
      clockOriginMs: null,
      theme: TEST_CHART_THEME,
    });

    expect(option.xAxis).toMatchObject({ min: -40, max: 80, axisLine: { onZero: false } });
    expect(option.yAxis).toMatchObject({ axisLine: { onZero: false } });
  });

  it('keeps the time axis and all unit axes at the plot edges in a run chart', () => {
    const option = buildRunTimeSeriesOption(
      fourUnitRun,
      defaultAxisAssignment(fourUnitRun.variables),
      { theme: TEST_CHART_THEME, width: null, xDomain: [-40, 80] }
    );

    expect(option.xAxis).toMatchObject({ min: -40, max: 80, axisLine: { onZero: false } });
    expect(option.yAxis).toMatchObject([
      { axisLine: { onZero: false } },
      { axisLine: { onZero: false } },
      { axisLine: { onZero: false } },
      { axisLine: { onZero: false } },
    ]);
  });
});
