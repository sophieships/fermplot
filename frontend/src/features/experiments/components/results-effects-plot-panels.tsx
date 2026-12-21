import { HeatmapChart, LineChart, ScatterChart } from 'echarts/charts';
import {
  GridComponent,
  MarkLineComponent,
  TooltipComponent,
  VisualMapComponent,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import { type CSSProperties, useId, useMemo } from 'react';
import { EChart } from '@/components/charts/echart';
import { SeriesSwatch } from '@/components/charts/series-swatch';
import type { EffectsFit, EffectsScreeningFit } from '@/lib/api/endpoints/study-results';
import { useChartTheme } from '@/lib/chart-theme';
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

function PlotPanel({ plot }: { plot: EffectsPlot }) {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className="min-w-0 rounded-md border bg-card p-3">
      <h5 id={headingId} className="text-sm font-medium wrap-anywhere">
        {plot.title}
      </h5>
      {plot.legend.length > 0 && (
        <ul aria-label="Plot legend" className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs">
          {plot.legend.map(({ label, color, symbol }) => (
            <li key={label} className="flex items-center gap-1.5 wrap-anywhere">
              {symbol === 'line' ? (
                <SeriesSwatch color={color} shape="line" />
              ) : (
                <span
                  aria-hidden="true"
                  style={{ '--plot-marker': color } as CSSProperties}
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
  return <PlotPanel plot={plot} />;
}

export function EffectsPlotPanels({ fit, label, unit }: PlotsProps) {
  const theme = useChartTheme();
  const plots = useMemo(
    () => [
      ...fittedResponsePlot(fit, label, unit, theme),
      ...settingFactors(fit).map((factor) => rawResponsePlot(fit, factor, label, unit, theme)),
      ...interactionPlots(fit, unit, theme),
      ...fit.factors.map((factor) => mainEffectPlot(fit, factor, unit, theme)),
    ],
    [fit, label, unit, theme]
  );
  return (
    <div className="mt-3 space-y-2">
      <p className="text-muted-foreground text-xs">
        Raw response points at the same level are offset horizontally.
      </p>
      <div className="grid min-w-0 gap-3 xl:grid-cols-2">
        {plots.map((plot) => (
          <PlotPanel key={plot.title} plot={plot} />
        ))}
      </div>
    </div>
  );
}
