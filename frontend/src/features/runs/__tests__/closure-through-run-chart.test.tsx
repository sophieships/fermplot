import { render, screen } from '@testing-library/react';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { expect, it, vi } from 'vitest';
import { ClosureThroughRunChart } from '../components/closure-through-run-chart';

vi.mock('@/components/charts/echart', () => ({
  EChart: ({ option }: { option: echarts.EChartsCoreOption }) => {
    echarts.use([SVGRenderer]);
    const chart = echarts.init(null, undefined, {
      renderer: 'svg',
      ssr: true,
      width: 520,
      height: 160,
    });
    try {
      chart.setOption(option);
      return <div dangerouslySetInnerHTML={{ __html: chart.renderToSVGString() }} />;
    } finally {
      chart.dispose();
    }
  },
}));

it('labels every ratio and hour tick differently when closure stays close to one', () => {
  const { container } = render(
    <ClosureThroughRunChart
      unit="mol/mol"
      refusalInputLabel={() => null}
      endpoints={[
        [1000.1, 0.9999],
        [1000.4, 1.0001],
      ].map(([end_hours, closure]) => ({
        end_hours,
        totals: { closure, closure_withheld: null },
      }))}
    />
  );
  const labels = Array.from(container.querySelectorAll('text'), (text) => text.textContent ?? '');
  const hours = labels.filter((label) => label.endsWith(' h'));
  const ratios = labels.filter((label) => /^(0\.9999|1\.0000)\d*$/.test(label));
  expect(hours.length).toBeGreaterThan(2);
  expect(new Set(hours).size).toBe(hours.length);
  expect(ratios.length).toBeGreaterThan(2);
  expect(new Set(ratios).size).toBe(ratios.length);
});

it('prints a ratio on the side of the reference line where it is drawn', () => {
  render(
    <ClosureThroughRunChart
      unit="mol/mol"
      refusalInputLabel={() => null}
      endpoints={[0.99996, 1, 1.00006].map((closure, index) => ({
        end_hours: index + 1,
        totals: { closure, closure_withheld: null },
      }))}
    />
  );
  expect(screen.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
    '1 h · 0.99996 mol/mol',
    '2 h · 1 mol/mol',
    '3 h · 1.0001 mol/mol',
  ]);
});
