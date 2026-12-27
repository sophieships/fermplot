import { expect, it } from 'vitest';
import { TEST_CHART_THEME } from '@/components/charts/__tests__/fixtures/chart-theme';
import { renderMetricPanelSvg } from '@/components/charts/__tests__/fixtures/metric-panel-svg';
import { buildCompareOverlayOption } from '../lib/compare-overlay-option';
import { cohortTreatments, treatmentPanels } from '../lib/compare-treatments';
import { mockTreatments } from './compare-view-fixtures';

it('breaks the shaded band at a single-run time and clips it after zoom', () => {
  const { grouped: comparison } = mockTreatments([3]);
  const [grid] = comparison.treatment_grids!;
  const [line] = comparison.treatment_series!;
  grid.times = [0, 1, 2, 3, 4];
  line.n = [3, 3, 1, 3, 3];
  line.mean = [1, 1, 1, 1, 1];
  line.sd = [2, 1, null, 1, 2];
  const panels = treatmentPanels(
    { comparison, metricCodes: ['product_concentration'], runIds: line.run_ids, units: 'strict' },
    cohortTreatments(comparison)
  );
  expect(panels[0].yDomain).toEqual([-1, 3]);
  const option = buildCompareOverlayOption({
    panels,
    xDomain: [0, 4],
    xMode: 'relative',
    clockOriginMs: null,
    eventBands: [],
    theme: TEST_CHART_THEME,
  });
  const fills = (svg: string) =>
    Array.from(svg.matchAll(/<path d="([^"]+)"[^>]*fill="blue"/g), ([, path]) => path);
  const full = fills(renderMetricPanelSvg(option, 640));
  expect(full).toHaveLength(2);
  for (const path of full) expect(path).toMatch(/^M[\d.]+ [\d.]+(?:L[\d.]+ [\d.]+){3}Z$/);
  expect(fills(renderMetricPanelSvg(option, 640, [3, 4]))).toHaveLength(1);
});
