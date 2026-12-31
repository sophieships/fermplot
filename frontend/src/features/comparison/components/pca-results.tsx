import { Link } from '@tanstack/react-router';
import { ScatterChart } from 'echarts/charts';
import { GridComponent, TooltipComponent } from 'echarts/components';
import * as echarts from 'echarts/core';
import { LabelLayout } from 'echarts/features';
import { CanvasRenderer } from 'echarts/renderers';
import { useState } from 'react';
import { EChart } from '@/components/charts/echart';
import { OptionSelect } from '@/components/option-select';
import { Button } from '@/components/ui/button';
import type { PcaResponse } from '@/lib/api/endpoints/runs';
import { useChartTheme } from '@/lib/chart-theme';
import { formatMeasurement, formatMeasurementValue } from '@/lib/format-measurement';
import { formatUnitSymbol } from '@/lib/units';
import { downloadComparisonCsv } from '../lib/compare-export';
import { componentLabel, type Fit, pcaCsv, pcaOption, variableLabel } from '../lib/pca';

echarts.use([ScatterChart, GridComponent, TooltipComponent, LabelLayout, CanvasRenderer]);

const levelColors = [
  'text-chart-1',
  'text-chart-2',
  'text-chart-3',
  'text-chart-4',
  'text-chart-5',
  'text-chart-6',
  'text-chart-7',
  'text-chart-8',
];

export function PcaResults({ data, fit }: { data: PcaResponse; fit: Fit }) {
  const theme = useChartTheme();
  const [color, setColor] = useState('');
  const [selected, setSelected] = useState(fit.run_ids[0]);
  const row = fit.run_ids.indexOf(selected);
  const projected = fit.projected_differences[row];
  const ranked = fit.variables
    .map((key, i) => ({ key, i, contribution: fit.distance_terms[row][i] }))
    .sort((a, b) => Math.abs(b.contribution) - Math.abs(a.contribution));
  const levels = data.options[color]?.levels;
  const conditions = Object.keys(data.options).filter((key) => data.options[key].levels);
  const centered = data.request.scaling === 'center';
  const units = new Set(fit.variables.map((key) => formatUnitSymbol(data.options[key].unit)));
  const outside = fit.explained.slice(2).reduce((sum, value) => sum + value, 0);
  const hidden = outside < 1e-12 ? 0 : outside;
  const distances = fit.residual_distances;
  const farthest = distances.indexOf(Math.max(...distances));
  const average = distances.reduce((sum, value) => sum + value, 0) / distances.length;
  function selectRun({ dataIndex }: { dataIndex: number }) {
    setSelected(fit.run_ids[dataIndex]);
  }
  return (
    <section className="space-y-3 text-sm" aria-label="PCA results">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="font-medium">
          {fit.run_ids.length} runs · {fit.variables.length} variables ·{' '}
          {centered ? 'Center only' : 'Unit variance'}
        </h2>
        {conditions.length > 0 && (
          <OptionSelect
            aria-label="Color by condition"
            className="w-auto max-w-full"
            value={color}
            onChange={setColor}
            options={[
              { value: '', label: 'Color by condition' },
              ...conditions.map((value) => ({ value, label: variableLabel(data, value) })),
            ]}
          />
        )}
        <Button
          variant="secondary"
          onClick={() => downloadComparisonCsv(pcaCsv(data, fit, color), 'PCA')}
        >
          Export PCA CSV
        </Button>
      </div>
      {centered && units.size > 1 && (
        <div role="note" className="font-medium">
          Units differ. With Center only, variables with larger numerical spreads can dominate the
          plot.
        </div>
      )}
      <div>
        PC1 and PC2 show {formatMeasurementValue((1 - hidden) * 100)}% of the variation.{' '}
        {formatMeasurementValue(hidden * 100)}% is outside the plot. Nearby runs are similar on
        these axes. PCA cannot establish cause.
      </div>
      {hidden > 0 && (
        <div>
          Largest distance outside the plot ·{' '}
          <button
            type="button"
            className="underline"
            onClick={() => setSelected(fit.run_ids[farthest])}
          >
            {data.runs[fit.run_ids[farthest]]}
          </button>{' '}
          {formatMeasurementValue(distances[farthest])} · Average {formatMeasurementValue(average)}{' '}
          · Selected run {formatMeasurementValue(distances[row])}
        </div>
      )}
      <details>
        <summary className="cursor-pointer">
          Explained variance · {componentLabel(fit, 0)} · {componentLabel(fit, 1)}
        </summary>
        <div className="mt-1 flex flex-wrap gap-3">
          {fit.explained.map((_, i) => (
            <span key={componentLabel(fit, i)}>{componentLabel(fit, i)}</span>
          ))}
        </div>
      </details>
      <div className="grid min-w-0 gap-3 lg:grid-cols-2">
        {(['scores', 'loadings'] as const).map((kind) => (
          <section key={kind} className="min-w-0 rounded-lg border bg-card p-3">
            <h3 className="font-medium">
              {kind === 'scores' ? 'Run scores' : 'Variable loadings'}
            </h3>
            <div className="mx-auto aspect-square w-full max-w-lg">
              <EChart
                echarts={echarts}
                notMerge
                style={{ width: '100%', height: '100%' }}
                option={pcaOption(fit, data, theme, kind, color, selected)}
                onEvents={kind === 'scores' ? { click: selectRun } : undefined}
              />
            </div>
            {kind === 'loadings' && (
              <div>Variables farther from zero on an axis have more weight on that axis.</div>
            )}
            {kind === 'scores' && levels && (
              <ul className="flex flex-wrap gap-3 text-xs" aria-label="Condition legend">
                {[...new Set(fit.run_ids.map((id) => levels[id]))].map((level, i) => (
                  <li key={JSON.stringify([level])}>
                    <span aria-hidden="true" className={levelColors[i % levelColors.length]}>
                      {['●', '■', '▲', '◆', '▰', '▼'][Math.floor(i / theme.series.length)]}
                    </span>{' '}
                    {level ?? 'Missing'}
                  </li>
                ))}
              </ul>
            )}
          </section>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <h3 className="font-medium">Differences from the cohort mean</h3>
        <OptionSelect
          aria-label="Inspect run"
          value={selected}
          className="w-auto max-w-full"
          onChange={setSelected}
          options={fit.run_ids.map((value) => ({ value, label: data.runs[value] }))}
        />
        <Link to="/runs/$id" params={{ id: selected }} target="_blank" className="underline">
          Open run
        </Link>
      </div>
      <div>
        The projected difference and contribution cover only PC1 and PC2. Positive contributions
        push the run away from the plot center. Negative ones pull it closer.
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-right tabular-nums">
          <thead>
            <tr>
              <th className="text-left">Variable</th>
              <th>Run</th>
              <th>Mean</th>
              <th>Difference</th>
              <th>PC1 loading</th>
              <th>PC2 loading</th>
              <th>Projected difference</th>
              <th>Contribution to distance²</th>
            </tr>
          </thead>
          <tbody>
            {ranked.map(({ key, i, contribution }) => {
              const option = data.options[key];
              const unit = formatUnitSymbol(option.unit);
              const value = fit.values[row][i];
              return (
                <tr key={key} className="border-t [&>td]:px-2 [&>td]:py-2 [&>td]:whitespace-nowrap">
                  <th className="text-left font-medium">
                    {i + 1} · {option.label}
                  </th>
                  <td>{formatMeasurement(value, unit)}</td>
                  <td>{formatMeasurement(fit.means[i], unit)}</td>
                  <td>{formatMeasurement(value - fit.means[i], unit)}</td>
                  <td>{formatMeasurementValue(fit.loadings[i][0])}</td>
                  <td>{formatMeasurementValue(fit.loadings[i][1])}</td>
                  <td>{formatMeasurement(projected[i], unit)}</td>
                  <td>{formatMeasurementValue(contribution)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
