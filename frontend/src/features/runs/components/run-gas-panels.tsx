import { useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';
import { LoadError } from '@/components/load-error';
import type { RunDataVariable } from '@/lib/api/endpoints/runs';
import { numericExtent } from '@/lib/numeric-extent';
import { acquisitionNameSuffixes, seriesColorSlots, withSuffix } from '@/lib/series-identity';
import { humanizeCode } from '@/lib/status';
import { metricNameWithoutUnit } from '@/lib/units';
import type { DataRevision } from '@/lib/validation/common.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { GAS_METRICS, gasCurve, gasSeriesQuery } from '../lib/run-gas';
import { MetricPanelGrid } from './metric-panel-grid';

export function RunGasPanels({
  runId,
  dataRevision,
  variables,
  slotColor,
}: {
  runId: string;
  dataRevision: DataRevision;
  variables: readonly RunDataVariable[];
  slotColor: (slot: number) => string;
}) {
  const { scopeKey } = useCurrentUser();
  const gas = useQuery(gasSeriesQuery(scopeKey, runId, dataRevision));
  const { panels, xDomain, slots } = useMemo(() => {
    const channels = variables.map((variable) => ({
      ...variable,
      metricCode: variable.variable_name,
    }));
    const suffixes = acquisitionNameSuffixes(channels);
    const panels = (gas.data?.data?.series ?? []).map((series) => {
      const { metric, unit, origin, acquisition_id } = series;
      const index = channels.findIndex(
        (channel) => channel.acquisition_id === acquisition_id && channel.metricCode === metric
      );
      const channel = channels[index];
      const label = GAS_METRICS[metric] ?? humanizeCode(metric);
      const curve = gasCurve(series);
      return {
        ...curve,
        code: JSON.stringify([origin, metric, unit, acquisition_id]),
        metricCode: metric,
        name:
          origin === 'derived'
            ? `${label} · Derived`
            : `${withSuffix(
                metricNameWithoutUnit(channel?.variable_display_name ?? label, unit),
                suffixes[index]
              )} · Reported`,
        unit,
        descriptors: channel ? [channel.descriptor] : undefined,
        chartPoints: curve.points,
        assayPoints: [],
        cursorStops: series.points.flatMap(({ time_hours, reason }) =>
          reason ? [time_hours] : []
        ),
        pointNotes: series.points.map(
          ({ reason, flag }) => flag ?? (reason ? humanizeCode(reason) : null)
        ),
      };
    });
    return {
      panels,
      xDomain: numericExtent(panels.flatMap((panel) => panel.points.map(([hours]) => hours))),
      slots: seriesColorSlots(panels.map((panel) => ({ ...panel, key: panel.code }))).series,
    };
  }, [gas.data, variables]);

  if (gas.error || gas.data?.refusal?.code === 'gas_source_invalid') {
    return (
      <LoadError
        error={gas.error ?? gas.data?.refusal?.message}
        onRetry={() => void gas.refetch()}
      />
    );
  }
  if (xDomain === null) return null;

  return (
    <section aria-labelledby="run-off-gas-heading" className="space-y-2">
      <h2 id="run-off-gas-heading" className="text-sm font-medium">
        Off-gas rates
      </h2>
      <MetricPanelGrid
        panels={panels}
        groupId={`run-gas-${runId}`}
        xDomain={xDomain}
        xMode="relative"
        clockOriginMs={null}
        events={[]}
        productionBand={null}
        slotColor={slotColor}
        seriesSlots={slots}
      />
    </section>
  );
}
