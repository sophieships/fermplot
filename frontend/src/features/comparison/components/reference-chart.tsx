import { useId, useMemo, useState } from 'react';
import { LineSample } from '@/components/charts/line-sample';
import { MetricPanel } from '@/components/charts/metric-panel';
import {
  type MetricPanelExtraSeries,
  type MetricPanelInput,
  panelSlotColor,
} from '@/components/charts/metric-panel-option';
import { TablePagination } from '@/components/table-pagination';
import type { ReferenceBand, ReferenceComparison } from '@/lib/api/endpoints/reference-sets';
import { useSlotColor } from '@/lib/chart-theme';
import { countLabel } from '@/lib/count-label';
import { formatMeasurementValue as value } from '@/lib/format-measurement';
import { numericExtent } from '@/lib/numeric-extent';
import { humanizeCode } from '@/lib/status';
import { formatUnitSymbol } from '@/lib/units';
import { renderBand } from '../lib/treatment-chart';

function metric({ panel }: ReferenceBand) {
  return [
    humanizeCode(panel.metric_code),
    panel.source_kind === 'assay' ? 'assay' : null,
    panel.method,
    panel.basis,
  ]
    .filter(Boolean)
    .join(' · ');
}

function chartOptions(band: ReferenceBand, data: ReferenceComparison, runId: string) {
  const { hours, low, high, median, target, individual, differences } = band;
  const curves = [
    { name: data.names[runId], values: target },
    ...(median.some((v) => v !== null) ? [{ name: 'Median · min–max', values: median }] : []),
    ...Object.entries(individual).map(([id, values]) => ({ name: data.names[id], values })),
  ];
  const series = curves.map(({ name, values }, slot) => ({
    name,
    slot,
    key: String(slot),
    dash: slot === 0 ? 0 : 1 + Math.floor(slot / 8),
    points: hours.map((h, i): [number, number | null] => [h, values[i]]),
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
      [low, high, target, ...Object.values(individual)].flat().filter((v) => v !== null)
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
      z: 1,
      name: 'Reference range',
      encode: { x: 0, y: [1, 2] },
      data: hours.map((h, i) => [h, low[i], high[i]]),
      renderItem: renderBand(panelSlotColor(1, theme), false),
    },
    {
      type: 'scatter',
      name: 'Outside range',
      z: 6,
      silent: true,
      symbol: 'diamond',
      symbolSize: 10,
      itemStyle: { color: theme.event, borderColor: theme.foreground, borderWidth: 1 },
      data: Object.keys(differences)
        .map(Number)
        .map((i) => [hours[i], target[i]]),
    },
  ];
  return { chart, extraSeries, series };
}

function BandPanel({
  band,
  data,
  runId,
}: {
  band: ReferenceBand;
  data: ReferenceComparison;
  runId: string;
}) {
  const [cursor, setCursor] = useState<number | null>(null);
  const groupId = useId();
  const color = useSlotColor();
  const { chart, extraSeries, series } = useMemo(
    () => chartOptions(band, data, runId),
    [band, data, runId]
  );
  const index = cursor === null ? 0 : Math.max(0, band.hours.indexOf(cursor));
  const n = band.n[index];
  return (
    <div className="min-w-0 space-y-2">
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
        {series.map((s) => (
          <span key={s.key} className="inline-flex items-center gap-1">
            <LineSample color={color(s.slot)} dash={s.dash} />
            {s.name}
          </span>
        ))}
        {Object.keys(band.differences).length > 0 && <span>◆ Outside range</span>}
      </div>
      <MetricPanel
        chart={chart}
        extraSeries={extraSeries}
        groupId={groupId}
        cursorHours={cursor}
        cursorStops={band.hours}
        onCursorChange={setCursor}
        showSlotSwatch={false}
        footnote={
          <span className="tabular-nums">
            {value(band.hours[index])} h · {countLabel(n, 'reference run')}{' '}
            {n >= 3
              ? `· Median ${value(band.median[index])} · Range ${value(band.low[index])}–${value(band.high[index])}`
              : '· Range needs 3 runs'}
          </span>
        }
      />
      <input
        className="w-full accent-primary"
        aria-label={`Inspect ${metric(band)} reference count by time`}
        type="range"
        min={0}
        max={band.hours.length - 1}
        value={index}
        aria-valuetext={`${band.hours[index]} h, ${n} reference runs`}
        onChange={(e) => setCursor(band.hours[e.target.valueAsNumber])}
      />
    </div>
  );
}

export function ReferenceChart({ data, runId }: { data: ReferenceComparison; runId: string }) {
  const [offset, setOffset] = useState(0);
  const rows = useMemo(
    () =>
      data.bands
        .flatMap((band) =>
          Object.entries(band.differences).map(([key, difference]) => ({
            band,
            difference,
            index: Number(key),
          }))
        )
        .sort((a, b) => a.band.hours[a.index] - b.band.hours[b.index]),
    [data]
  );
  if (!data.bands.length)
    return (
      <div role="status">No shared readings in this alignment. Try another alignment or set.</div>
    );
  return (
    <>
      <details className="min-w-0 text-sm">
        <summary className="cursor-pointer">
          {countLabel(data.input_revisions.length - 1, 'reference run')} · Input revisions
        </summary>
        {data.input_revisions.map((r) => (
          <div key={r.run_id}>
            {data.names[r.run_id]} · revision {r.data_revision}
          </div>
        ))}
      </details>
      <div className="min-w-0 space-y-3">
        <h3 className="text-sm font-medium">
          {data.bands.some((band) => band.median.some((v) => v !== null))
            ? `${countLabel(rows.length, 'reading')} outside the reference range`
            : 'Individual runs · Fewer than 3 references overlap'}
        </h3>
        {rows.length > 0 && (
          <>
            <div className="max-h-48 overflow-auto">
              <table className="w-full text-left text-sm tabular-nums">
                <thead className="sticky top-0 bg-background">
                  <tr>
                    <th className="pr-3">Time</th>
                    <th className="pr-3">Metric</th>
                    <th>Difference</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.slice(offset, offset + 25).map(({ band, index, difference }, i) => (
                    <tr key={offset + i} className="border-t align-top">
                      <td className="whitespace-nowrap py-1 pr-3">{band.hours[index]} h</td>
                      <td className="pr-3">{metric(band)}</td>
                      <td>
                        {value(Math.abs(difference))} {formatUnitSymbol(band.panel.unit_symbol)}{' '}
                        {difference > 0 ? 'above' : 'below'} · outside the range of these{' '}
                        {band.n[index]} runs
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <TablePagination
              offset={offset}
              limit={25}
              total={rows.length}
              onOffsetChange={setOffset}
              label="Outside readings"
            />
          </>
        )}
      </div>
      {data.bands.map((band) => (
        <BandPanel key={JSON.stringify(band.panel)} band={band} data={data} runId={runId} />
      ))}
    </>
  );
}
