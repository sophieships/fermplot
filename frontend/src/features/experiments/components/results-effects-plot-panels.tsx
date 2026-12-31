import { HeatmapChart, LineChart, ScatterChart } from 'echarts/charts';
import {
  GridComponent,
  MarkLineComponent,
  TooltipComponent,
  VisualMapComponent,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import { useCallback, useId, useMemo } from 'react';
import { EChart } from '@/components/charts/echart';
import { FigureButton } from '@/components/charts/figure-menu';
import { SeriesSwatch } from '@/components/charts/series-swatch';
import type { EffectsFit, EffectsScreeningFit } from '@/lib/api/endpoints/study-results';
import { lightChartTheme, useChartTheme } from '@/lib/chart-theme';
import { settingFactors } from '../lib/effects-display';
import {
  type EffectsPlot,
  fittedResponsePlot,
  halfNormalPlot,
  interactionPlots,
  mainEffectPlot,
  rawResponsePlot,
} from '../lib/effects-plot-option';

echarts.use([
  HeatmapChart,
  LineChart,
  ScatterChart,
  GridComponent,
  MarkLineComponent,
  TooltipComponent,
  VisualMapComponent,
  CanvasRenderer,
]);

function PlotPanel({ plot, light }: { plot: EffectsPlot; light: () => EffectsPlot }) {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className="min-w-0 rounded-md border bg-card p-3">
      <h5 id={headingId} className="text-sm font-medium wrap-anywhere">
        {plot.title}
      </h5>
      <FigureButton read={() => ({ name: plot.title, panels: [light()] })} />
      {plot.legend.length > 0 && (
        <ul aria-label="Plot legend" className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs">
          {plot.legend.map(({ label, color, symbol }) => (
            <li key={label} className="flex items-center gap-1.5 wrap-anywhere">
              {symbol === 'line' ? (
                <SeriesSwatch color={color} shape="line" />
              ) : (
                <span
                  aria-hidden="true"
                  style={{ '--plot-marker': color }}
                  className="font-mono text-(--plot-marker)"
                >
                  {symbol === 'center' ? '◆' : '○'}
                </span>
              )}
              {label}
            </li>
          ))}
        </ul>
      )}
      <div role="img" aria-label={plot.description}>
        <EChart
          echarts={echarts}
          option={plot.option}
          notMerge
          style={{ height: 240, width: '100%' }}
        />
      </div>
      {plot.table && (
        <details className="mt-1 text-xs">
          <summary className="cursor-pointer rounded py-1 focus-visible:outline-2 focus-visible:outline-ring">
            Plot data · {plot.table.label}
          </summary>
          <div
            role="region"
            aria-label={`Plot data for ${plot.title}`}
            tabIndex={0}
            className="max-h-56 overflow-auto rounded border"
          >
            <table className="w-full text-left tabular-nums">
              <caption className="sr-only">{plot.description}</caption>
              <thead className="border-b">
                <tr>
                  {plot.table.headings.map((heading, index) => (
                    <th key={index} scope="col" className="p-2">
                      {heading}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y">
                {plot.table.rows.map(([setting, ...values], index) => (
                  <tr key={index}>
                    <th scope="row" className="p-2 font-normal">
                      {setting}
                    </th>
                    {values.map((value, column) => (
                      <td key={column} className="p-2">
                        {value}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </section>
  );
}

interface PlotsProps {
  fit: EffectsFit;
  label: string;
  unit?: string;
}

export function ScreeningPlot({ fit, unit }: { fit: EffectsScreeningFit; unit?: string }) {
  const theme = useChartTheme();
  const plot = useMemo(() => halfNormalPlot(fit, unit, theme), [fit, unit, theme]);
  return <PlotPanel plot={plot} light={() => halfNormalPlot(fit, unit, lightChartTheme())} />;
}

export function EffectsPlotPanels({ fit, label, unit }: PlotsProps) {
  const theme = useChartTheme();
  const build = useCallback(
    (theme: ReturnType<typeof lightChartTheme>) => [
      ...fittedResponsePlot(fit, label, unit, theme),
      ...settingFactors(fit).map((factor) => rawResponsePlot(fit, factor, label, unit, theme)),
      ...interactionPlots(fit, unit, theme),
      ...fit.factors.map((factor) => mainEffectPlot(fit, factor, unit, theme)),
    ],
    [fit, label, unit]
  );
  const plots = useMemo(() => build(theme), [build, theme]);
  return (
    <div className="mt-3 space-y-2">
      <p className="text-muted-foreground text-xs">
        Raw response points at the same level are offset horizontally.
      </p>
      {plots.length > 1 && (
        <FigureButton
          label="Export grid"
          read={() => ({ name: `${label}-effects`, panels: build(lightChartTheme()) })}
        />
      )}
      <div className="grid min-w-0 gap-3 xl:grid-cols-2">
        {plots.map((plot, index) => (
          <PlotPanel key={plot.title} plot={plot} light={() => build(lightChartTheme())[index]} />
        ))}
      </div>
    </div>
  );
}
