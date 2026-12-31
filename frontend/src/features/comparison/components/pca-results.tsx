import { Link, useRouter } from '@tanstack/react-router';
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
  const router = useRouter();
  const [color, setColor] = useState('');
  const [selected, setSelected] = useState(fit.run_ids[0]);
  const row = fit.run_ids.indexOf(selected);
  const projected = fit.projected_differences[row];
  const ranked = fit.variables
    .map((key, i) => ({ key, i, contribution: fit.distance_terms[row][i] }))
    .sort((a, b) => b.contribution - a.contribution);
  const levels = data.options[color]?.levels;
  const conditions = Object.keys(data.options).filter((key) => data.options[key].levels);
  function openRun({ dataIndex }: { dataIndex: number }) {
    const id = fit.run_ids[dataIndex];
    setSelected(id);
    window.open(
      router.buildLocation({ to: '/runs/$id', params: { id } }).href,
      '_blank',
      'noopener,noreferrer'
    );
  }
  return (
    <section className="space-y-3 text-sm" aria-label="PCA results">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="font-medium">
          {fit.run_ids.length} runs · {fit.variables.length} variables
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
      <div>
        Nearby runs have similar scores on these two axes. Other differences can be hidden. PCA
        cannot establish cause.
      </div>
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
                onEvents={kind === 'scores' ? { click: openRun } : undefined}
              />
            </div>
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
        Positive contributions push the run away from the center of the score plot. Negative ones
        pull it closer.
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-right tabular-nums">
          <thead>
            <tr>
              <th className="text-left">Variable</th>
              <th>Run</th>
              <th>Mean</th>
              <th>Difference</th>
              <th>PC1 + PC2 difference</th>
              <th>Contribution to distance²</th>
              <th>PC1 loading</th>
              <th>PC2 loading</th>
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
                  <td>{formatMeasurement(projected[i], unit)}</td>
                  <td>{formatMeasurementValue(contribution)}</td>
                  <td>{formatMeasurementValue(fit.loadings[i][0])}</td>
                  <td>{formatMeasurementValue(fit.loadings[i][1])}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
