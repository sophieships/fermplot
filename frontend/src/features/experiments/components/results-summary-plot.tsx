import { ScatterChart } from 'echarts/charts';
import { GridComponent, MarkLineComponent, TooltipComponent } from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import { useMemo } from 'react';
import { EChart } from '@/components/charts/echart';
import { FigureButton } from '@/components/charts/figure-menu';
import type {
  ResponseSummary,
  SummaryOptions,
  SummaryRunContext,
} from '@/lib/api/endpoints/study-results';
import { lightChartTheme, useChartTheme } from '@/lib/chart-theme';
import { countLabel, pluralize } from '@/lib/count-label';
import { blockLabel } from '@/lib/results-display';
import { conditionText, type FactorUnitLabels } from '../lib/factor-unit-label';
import { pointDescription, summaryPlotModel, summaryPlotOption } from '../lib/summary-plot-option';

echarts.use([ScatterChart, GridComponent, MarkLineComponent, TooltipComponent, CanvasRenderer]);

export function ResultsSummaryPlot({
  response,
  runs,
  options,
  factorUnits,
}: {
  response: ResponseSummary;
  runs: readonly SummaryRunContext[];
  options: SummaryOptions;
  factorUnits: FactorUnitLabels;
}) {
  const theme = useChartTheme();
  const model = useMemo(
    () => summaryPlotModel(response, runs, options, theme, factorUnits),
    [response, runs, options, theme, factorUnits]
  );
  const figuresFor = (
    model: ReturnType<typeof summaryPlotModel>,
    theme: ReturnType<typeof lightChartTheme>
  ) =>
    model.panels.map((panel) => ({
      title: [
        response.response.label,
        response.output_unit?.symbol ?? response.balance_unit,
        panel.title,
        blockLabel(panel.block),
        panel.unitLabel,
      ]
        .filter(Boolean)
        .join(' · '),
      legend: [
        ...model.levels,
        { label: 'Level mean', color: theme.foreground, symbol: 'line' },
        ...model.bounds.map(({ side, declared }) => ({
          label: [side + ' limit', declared, response.output_unit?.symbol ?? response.balance_unit]
            .filter(Boolean)
            .join(' '),
          color: theme.mutedForeground,
          symbol: 'line',
          dash: [5, 3],
        })),
      ],
      option: summaryPlotOption(panel, model, response, options, theme),
    }));
  const figures = figuresFor(model, theme);
  function lightFigures() {
    const light = lightChartTheme();
    return figuresFor(summaryPlotModel(response, runs, options, light, factorUnits), light);
  }
  const count = response.plot?.points.length ?? 0;
  if (!count)
    return <p className="text-muted-foreground text-sm">No eligible run values to plot.</p>;
  return (
    <section
      aria-label={`Factor plot for ${response.response.label}`}
      className="space-y-3 border-y py-3"
    >
      <header className="space-y-1">
        <h4 className="text-sm font-medium">Run values by {model.source} factor</h4>
        <p className="text-muted-foreground text-xs">
          {countLabel(count, 'run point')} · {countLabel(response.members.length, 'run')} on the
          table page. Coincident points are offset horizontally; values are unchanged.
        </p>
        <p className="text-muted-foreground text-xs">
          Response: {response.response.label}
          {response.output_unit ? ` (${response.output_unit.symbol})` : ''}. All panels share the
          response scale.
          {options.second_factor_id
            ? ` ${countLabel(model.missingSecondary, 'run')} ${pluralize(model.missingSecondary, 'has', 'have')} no ${model.source} second-factor value.`
            : ''}
        </p>
      </header>
      <ul aria-label="Plot legend" className="flex flex-wrap gap-x-4 gap-y-2 text-xs">
        {model.levels.map((level) => (
          <li key={level.key} className="flex min-w-0 items-start gap-1.5">
            <span aria-hidden="true" className="shrink-0 font-mono" style={{ color: level.color }}>
              {
                { circle: '●', rect: '■', triangle: '▲', diamond: '◆', roundRect: '▰', pin: '▼' }[
                  level.symbol
                ]
              }
            </span>
            <span className="break-words">{level.label}</span>
          </li>
        ))}
        <li className="flex items-center gap-1.5">
          <span aria-hidden="true">━</span>Level mean
          {options.second_factor_id ? ' (all second-factor levels)' : ''}
        </li>
        {model.bounds.map(({ side, declared }) => (
          <li key={side} className="flex min-w-0 items-center gap-1.5">
            <span
              aria-hidden="true"
              className="w-4 shrink-0 border-t border-dashed border-muted-foreground"
            />
            <span className="break-words">
              {side} limit {declared} {response.output_unit?.symbol ?? response.balance_unit}
            </span>
          </li>
        ))}
      </ul>
      {figures.length > 1 && (
        <FigureButton
          label="Export grid"
          read={() => ({ name: response.response.label + '-factors', panels: lightFigures() })}
        />
      )}
      <div className="grid min-w-0 gap-3 xl:grid-cols-2">
        {model.panels.map((panel, index) => (
          <section
            key={panel.key}
            aria-label={`${panel.title} · ${blockLabel(panel.block)}`}
            className="min-w-0 border p-2"
          >
            <h5 className="break-words text-sm font-medium">
              {panel.title} · {blockLabel(panel.block)}
            </h5>
            <FigureButton
              read={() => ({ name: figures[index].title, panels: [lightFigures()[index]] })}
            />
            {panel.unitLabel && (
              <p className="text-muted-foreground break-words text-xs">{panel.unitLabel}</p>
            )}
            <div
              role="img"
              aria-label={`${panel.points.length} run points, ${panel.means.length} level means. ${panel.missing ? 'Missing factor values in a separate strip.' : panel.numeric ? 'Numeric factor axis.' : 'Categorical factor columns.'} Exact values are available in Plot data below.`}
            >
              <EChart
                echarts={echarts}
                option={figures[index].option}
                notMerge
                style={{ height: 260, width: '100%' }}
              />
            </div>
            {!panel.points.length && (
              <p className="text-muted-foreground text-xs">No eligible runs in this facet.</p>
            )}
          </section>
        ))}
      </div>
      <details className="text-sm">
        <summary className="cursor-pointer rounded py-1 focus-visible:outline-2 focus-visible:outline-ring">
          Plot data · all {count} eligible runs
        </summary>
        <div
          role="region"
          aria-label="Complete plot data"
          tabIndex={0}
          className="mt-2 overflow-x-auto rounded border"
        >
          <table className="w-full min-w-[640px] text-left text-xs">
            <caption className="sr-only">
              Exact plot values and retained execution pins, independent of the member page
            </caption>
            <thead className="border-b">
              <tr>
                <th scope="col" className="p-2">
                  Run / context
                </th>
                <th scope="col" className="p-2">
                  {model.source} primary factor
                </th>
                {options.second_factor_id && (
                  <th scope="col" className="p-2">
                    {model.source} second factor
                  </th>
                )}
                <th scope="col" className="p-2">
                  Exact response{response.output_unit ? ` (${response.output_unit.symbol})` : ''}
                </th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {model.panels
                .flatMap((panel) => panel.points)
                .map((datum) => (
                  <tr key={datum.point.run_id}>
                    <th scope="row" className="max-w-64 p-2 font-normal">
                      <span className="font-medium">{datum.run.name}</span>
                      <span className="text-muted-foreground block">
                        {pointDescription(datum, response, options, model)
                          .slice(options.second_factor_id ? 4 : 3)
                          .join(' · ')}
                      </span>
                      <details>
                        <summary className="cursor-pointer py-1">Retained pins</summary>
                        <dl className="break-all font-mono">
                          <dt>Run</dt>
                          <dd>{datum.point.run_id}</dd>
                          <dt>Execution</dt>
                          <dd>{datum.point.analysis_run_id}</dd>
                          <dt>Result</dt>
                          <dd>{datum.point.analysis_result_id}</dd>
                          <dt>Input manifest</dt>
                          <dd>{datum.point.input_manifest_id}</dd>
                        </dl>
                      </details>
                    </th>
                    <td className="max-w-64 break-words p-2">
                      {conditionText(datum.point.primary, model.source, factorUnits)}
                    </td>
                    {options.second_factor_id && (
                      <td className="max-w-64 break-words p-2">
                        {conditionText(datum.point.secondary, model.source, factorUnits)}
                      </td>
                    )}
                    <td className="p-2 font-mono tabular-nums">{datum.point.value}</td>
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}
