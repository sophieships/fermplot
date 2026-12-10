import { describe, expect, it } from 'vitest';
import {
  metricPanelInput,
  renderMetricPanelSvg,
} from '@/components/charts/__tests__/fixtures/metric-panel-svg';
import { buildMetricPanelOption } from '@/components/charts/metric-panel-option';
import { decodeComparison } from '@/lib/api/endpoints/run-series';
import { cohortHoverRows, cohortPanels } from '../lib/compare-cohort';
import { assaySeries } from './compare-assay-fixtures';
import { comparison, RUN_A } from './compare-view-fixtures';

describe('Compare assay markers', () => {
  it('renders one marker per sample without a connecting line', () => {
    const decoded = decodeComparison({ ...comparison([]), assay_series: [assaySeries()] });
    const [panel] = cohortPanels({
      comparison: decoded,
      metricCodes: ['methanol_conc'],
      runIds: [RUN_A],
      runNames: new Map([[RUN_A, 'Run A']]),
      runStyles: new Map(),
      units: 'strict',
      mode: 'relative',
    });
    const option = buildMetricPanelOption(
      metricPanelInput({
        metricName: panel.name,
        unit: panel.unit,
        events: [],
        productionBand: null,
        yDomain: panel.yDomain,
        series: panel.series.map((entry) => ({
          key: entry.seriesId,
          name: entry.seriesName,
          slot: entry.slot,
          dash: entry.dash,
          points: entry.points,
          gapSpans: entry.gapSpans,
          assayPoints: entry.assayPoints,
          flaggedPoints: entry.flaggedPoints,
        })),
      })
    );
    const svg = renderMetricPanelSvg(option);
    expect(svg.match(/<path[^>]+fill="blue"/g)).toHaveLength(2);
    expect(svg).not.toMatch(/<path d="[^"]+L[^"]*"[^>]+stroke="blue"/);
    expect(cohortHoverRows(panel, 0, (entry) => entry.seriesName)[0]?.observation).toBe(
      'First draw'
    );
  });

  it('rejects a response with a missing sample code before rendering', () => {
    expect(() =>
      decodeComparison({
        ...comparison([]),
        assay_series: [assaySeries(RUN_A, { sample_codes: ['S-1'] })],
      })
    ).toThrow('sample_codes must contain 2 points');
  });
});
