import { useId, useMemo, useState } from 'react';
import { LineSample } from '@/components/charts/line-sample';
import { MetricPanel } from '@/components/charts/metric-panel';
import {
  type MetricPanelExtraSeries,
  type MetricPanelInput,
  panelSlotColor,
} from '@/components/charts/metric-panel-option';
import type { ReferenceBand, ReferenceComparison } from '@/lib/api/endpoints/reference-sets';
import { CHART_SLOT_COUNT, useChartTheme } from '@/lib/chart-theme';
import { countLabel } from '@/lib/count-label';
import { formatTickValue, formatMeasurementValue as value } from '@/lib/format-measurement';
import { numericExtent } from '@/lib/numeric-extent';
import { humanizeCode } from '@/lib/status';
import { exclusionReasonLabels } from '@/lib/treatment-exclusions';
import { formatUnitSymbol } from '@/lib/units';
import { renderBand } from '../lib/treatment-chart';

const reasons: Record<string, string> = {
  ...exclusionReasonLabels,
  other_version: 'Different metric version',
  other_unit: 'Different unit',
  other_series: 'Different method, basis or source',
  no_matching_references: 'No matching references',
};
const time = (h: number) => `${formatTickValue(h, 1 / 3600)} h`;

function metric({ panel }: Pick<ReferenceBand, 'panel'>) {
  return [
    humanizeCode(panel.metric_code),
    panel.metric_version === null ? null : `v${panel.metric_version}`,
    panel.source_kind === 'assay' ? 'assay' : null,
    panel.method,
    panel.basis,
  ]
    .filter(Boolean)
    .join(' · ');
}

function chartOptions(band: ReferenceBand, data: ReferenceComparison, runId: string) {
  const { hours, low, high, median, target, individual, differences, observed } = band;
  function points(key: string, ...columns: (number | null)[][]) {
    const gaps = new Set(band.gaps[key]);
    return hours.flatMap((h, i) => {
      const row = [h, ...columns.map((c) => c[i])];
      if (i === 0) return [row];
      if (gaps.has(i - 1)) return [[h, ...columns.map(() => null)], row];
      return band.stepped && columns.every((c) => c[i] !== null && c[i - 1] !== null)
        ? [[h, ...columns.map((c) => c[i - 1])], row]
        : [row];
    });
  }
  const ids = data.input_revisions.map((r) => r.run_id).filter((id) => id !== runId);
  const slot = (id: string) => (id === runId ? 0 : 2 + (ids.indexOf(id) % (CHART_SLOT_COUNT - 2)));
  const curves = [
    ...ids
      .filter((id) => individual[id] || observed[id])
      .map((id) => ({
        key: id,
        name: data.names[id],
        slot: slot(id),
        values: individual[id] ?? [],
        dash: 1 + Math.floor(ids.indexOf(id) / (CHART_SLOT_COUNT - 2)),
      })),
    ...(median.some((v) => v !== null)
      ? [{ key: 'band', name: 'Median', slot: 1, values: median, dash: 1 }]
      : []),
    { key: runId, name: data.names[runId], slot: 0, values: target, dash: 0 },
  ];
  const series = curves.map(({ key, name, slot, values, dash }) => ({
    name,
    slot,
    key,
    dash,
    points: values.length ? (points(key, values) as [number, number | null][]) : [],
    gapSpans: [],
    flaggedPoints: [],
  }));
  const chart: Omit<MetricPanelInput, 'theme'> = {
    series,
    metricName: metric(band),
    unit: band.panel.unit_symbol,
    xMode: 'relative',
    xDomain:
      hours.length === 1 ? [hours[0] - 0.5, hours[0] + 0.5] : [hours[0], hours[hours.length - 1]],
    yDomain: numericExtent(
      [
        low,
        high,
        target,
        ...Object.values(individual),
        Object.values(observed).flatMap((rows) => rows.map((row) => row[1])),
      ]
        .flat()
        .filter((v) => v !== null)
    ),
    xAxisName: data.anchor ? `Hours from ${data.anchor}` : 'Elapsed time (h)',
    alignedToEvent: Boolean(data.anchor),
    clockOriginMs: null,
    productionBand: null,
    events: [],
    flaggedPoints: [],
  };
  const extraSeries: MetricPanelExtraSeries = ({ theme }) => [
    {
      type: 'custom',
      silent: true,
      clip: true,
      z: 0,
      name: 'Lowest to highest',
      encode: { x: 0, y: [1, 2] },
      data: points('band', low, high),
      renderItem: renderBand(panelSlotColor(1, theme), false),
    },
    ...Object.entries(observed).map(([id, readings]) => ({
      type: 'scatter' as const,
      name: data.names[id],
      z: id === runId ? 4 : 1,
      silent: true,
      symbolSize: 7,
      itemStyle: {
        color: panelSlotColor(slot(id), theme),
        borderColor: theme.card,
        borderWidth: 1,
      },
      data: readings,
    })),
    {
      type: 'scatter',
      name: 'Outside range',
      z: 6,
      silent: true,
      symbol: 'diamond',
      symbolSize: 10,
      itemStyle: { color: theme.event, borderColor: theme.foreground, borderWidth: 1 },
      data: differences.map((row) => [row.hours, row.value]),
    },
  ];
  return { chart, extraSeries, series };
}

type PanelProps = { band: ReferenceBand; data: ReferenceComparison; runId: string };

function Departures({ band, data, between = false }: PanelProps & { between?: boolean }) {
  const total = between ? band.between_count : band.outside_count;
  const rows = between ? band.between : band.differences;
  if (!total) return null;
  const title = between ? 'Between reference samples' : 'Outside readings';
  return (
    <details open className="text-sm">
      <summary className="cursor-pointer font-medium">
        {title} · {total}
        {total > rows.length && ` · Largest ${rows.length} shown, ${total - rows.length} more`}
      </summary>
      <div
        role="region"
        aria-label={title}
        tabIndex={0}
        className="max-h-48 overflow-auto focus-visible:ring-2 focus-visible:ring-ring"
      >
        <table className="w-full text-left text-sm tabular-nums">
          <thead className="sticky top-0 bg-background">
            <tr>
              <th className="pr-3">Time</th>
              <th className="pr-3">Metric</th>
              <th>{between ? 'Samples used' : 'Difference'}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.hours} className="border-t align-top">
                <td className="whitespace-nowrap py-1 pr-3">{time(row.hours)}</td>
                <td className="pr-3">{metric(band)}</td>
                <td>
                  {between ? (
                    Object.entries(row.brackets).map(([id, [a, b]]) => (
                      <div key={id}>
                        {data.names[id]} · {time(a)} – {time(b)}
                      </div>
                    ))
                  ) : (
                    <>
                      {value(Math.abs(row.difference))} {formatUnitSymbol(band.panel.unit_symbol)}{' '}
                      {row.difference > 0 ? 'above' : 'below'} · outside the range of these {row.n}{' '}
                      runs
                    </>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

function Exclusions({
  excluded,
  names,
}: Pick<ReferenceBand, 'excluded'> & Pick<ReferenceComparison, 'names'>) {
  return Object.entries(excluded).map(([id, reason]) => (
    <div key={id} className="text-xs">
      {names[id]} · {reasons[reason]}
    </div>
  ));
}

function BandPanel(props: PanelProps) {
  const { band, data, runId } = props;
  const [cursor, setCursor] = useState<number | null>(null);
  const groupId = useId();
  const theme = useChartTheme();
  const { chart, extraSeries, series } = useMemo(
    () => chartOptions(band, data, runId),
    [band, data, runId]
  );
  const index = cursor === null ? 0 : Math.max(0, band.hours.indexOf(cursor));
  const n = band.n[index];
  const label = [
    time(band.hours[index]),
    `${data.names[runId]} ${value(band.target[index])}`,
    n >= 3
      ? `Median ${value(band.median[index])} · Lowest to highest of these ${n} runs ${value(band.low[index])}–${value(band.high[index])}`
      : `${countLabel(n, 'reference run')} · Range needs 3 runs`,
    ...Object.entries(band.individual).flatMap(([id, values]) =>
      values[index] === null ? [] : [`${data.names[id]} ${value(values[index])}`]
    ),
  ].join(' · ');
  return (
    <div className="min-w-0 space-y-2">
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
        {series.map((s) => (
          <span key={s.key} className="inline-flex items-center gap-1">
            <LineSample color={panelSlotColor(s.slot, theme)} dash={s.dash} />
            {s.name}
          </span>
        ))}
        {band.outside_count > 0 && (
          <span className="inline-flex items-center gap-1">
            <svg aria-hidden="true" width="11" height="11" viewBox="0 0 12 12">
              <path d="M6 1 11 6 6 11 1 6Z" fill={theme.event} stroke={theme.foreground} />
            </svg>
            Outside readings
          </span>
        )}
      </div>
      <MetricPanel
        chart={chart}
        extraSeries={extraSeries}
        groupId={groupId}
        cursorHours={cursor}
        cursorStops={band.hours}
        onCursorChange={setCursor}
        showSlotSwatch={false}
        footnote={<span className="tabular-nums">{label}</span>}
      />
      <input
        className="w-full accent-primary"
        aria-label={`Inspect ${metric(band)} by time`}
        type="range"
        min={0}
        max={band.hours.length - 1}
        value={index}
        aria-valuetext={label}
        onChange={(e) => setCursor(band.hours[e.target.valueAsNumber])}
      />
      <Exclusions excluded={band.excluded} names={data.names} />
      <Departures {...props} />
      <Departures {...props} between />
    </div>
  );
}

export function ReferenceChart({ data, runId }: { data: ReferenceComparison; runId: string }) {
  return (
    <>
      <details className="min-w-0 text-sm">
        <summary className="cursor-pointer">
          {countLabel(data.input_revisions.length - 1, 'selected reference run')} · Input revisions
        </summary>
        {data.input_revisions.map((r) => (
          <div key={r.run_id}>
            {data.names[r.run_id]} · revision {r.data_revision}
          </div>
        ))}
      </details>
      {!data.bands.length && (
        <div role="status">No shared readings in this alignment. Try another alignment or set.</div>
      )}
      {data.withheld.map((row) => (
        <div key={JSON.stringify(row.panel)} className="text-sm">
          {metric(row)} {formatUnitSymbol(row.panel.unit_symbol)} · {data.names[runId]} ·{' '}
          {reasons[row.reason]}
          <Exclusions excluded={row.excluded} names={data.names} />
        </div>
      ))}
      {data.bands.map((band) => (
        <BandPanel key={JSON.stringify(band.panel)} band={band} data={data} runId={runId} />
      ))}
    </>
  );
}
