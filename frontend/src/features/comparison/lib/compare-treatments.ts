import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { countLabel } from '@/lib/count-label';
import { formatColumnValue } from '@/lib/format-measurement';
import { numericExtent } from '@/lib/numeric-extent';
import { assignRunStyles, type RunStyle } from '@/lib/run-styles';
import { frameAxisName, withSuffix } from '@/lib/series-identity';
import { humanizeCode } from '@/lib/status';
import { formatUnitSymbol, metricNameWithoutUnit } from '@/lib/units';
import {
  type CohortPanel,
  type CohortPanelInput,
  type CohortRunSeries,
  panelUnit,
} from './compare-cohort';

export interface CohortTreatment extends RunStyle {
  id: string;
  name: string;
  runIds: readonly string[];
}

type TreatmentGrid = NonNullable<RunComparisonResponse['treatment_grids']>[number];
type TreatmentLine = NonNullable<RunComparisonResponse['treatment_series']>[number];

export function treatmentExperimentId(comparison: RunComparisonResponse): string | undefined {
  const homeRun = comparison.treatments?.find(({ kind }) => kind !== 'reference_run')?.run_ids[0];
  return comparison.runs.find(({ id }) => id === homeRun)?.experiment_id ?? undefined;
}

export function cohortTreatments(comparison: RunComparisonResponse): CohortTreatment[] {
  const treatments = comparison.treatments ?? [];
  const ids = treatments.map(({ id }) => id);
  const styles = assignRunStyles(ids, new Map(ids.map((id, index) => [id, index])), new Map());
  return treatments.map(({ id, label, run_ids }) => ({
    id,
    name: label,
    runIds: run_ids,
    ...styles.get(id)!,
  }));
}

function meanSeries(
  line: TreatmentLine,
  grid: TreatmentGrid,
  treatment: CohortTreatment,
  toleranceHours: number
): CohortRunSeries {
  const { id, name, slot, dash, condition } = treatment;
  const samples = grid.times.map((hours, index) => {
    const value = line.mean[index];
    return {
      hours,
      timeHours: hours,
      value,
      pointNote:
        value === null
          ? undefined
          : `${formatColumnValue(value, 2)} · mean of ${countLabel(line.n[index], 'run')}`,
      timestampUtc: null,
      sourceTimeHours: null,
      gapAfter: false,
    };
  });
  return {
    seriesId: JSON.stringify([grid.panel_id, id]),
    seriesName: name,
    runId: id,
    runName: name,
    slot,
    dash,
    condition,
    samples,
    points: samples.map(({ hours, value }) => [hours, value]),
    unit: grid.panel.unit_symbol,
    gapSpans: [],
    assayPoints: [],
    flaggedPoints: [],
    pointCount: samples.length,
    originalPointCount: samples.length,
    downsampled: false,
    summary: null,
    toleranceHours,
  };
}

function plottedUnit(grid: TreatmentGrid): string | null {
  return formatUnitSymbol(grid.panel.unit_symbol) ?? null;
}

export function treatmentPanels(
  {
    comparison,
    metricCodes,
    runIds,
    units,
  }: Pick<CohortPanelInput, 'comparison' | 'metricCodes' | 'runIds' | 'units'>,
  treatments: readonly CohortTreatment[]
): CohortPanel[] {
  const grids = comparison.treatment_grids ?? [];
  const byPanel = new Map<string, TreatmentLine[]>();
  for (const line of comparison.treatment_series ?? []) {
    if (line.mean.every((value) => value === null)) continue;
    const lines = byPanel.get(line.panel_id) ?? [];
    lines.push(line);
    byPanel.set(line.panel_id, lines);
  }
  const byTreatment = new Map(treatments.map((treatment) => [treatment.id, treatment]));
  return metricCodes.flatMap((metricCode) => {
    const metric = comparison.metrics.find(({ variable_name }) => variable_name === metricCode);
    const matching = grids.filter(
      (grid) => grid.panel.metric_code === metricCode && byPanel.has(grid.panel_id)
    );
    const unitsByRun = new Map<string, (string | null)[]>();
    for (const grid of matching) {
      for (const id of byPanel.get(grid.panel_id)!.flatMap((line) => line.run_ids)) {
        const runUnits = unitsByRun.get(id) ?? [];
        runUnits.push(grid.panel.unit_symbol);
        unitsByRun.set(id, runUnits);
      }
    }
    const majority =
      formatUnitSymbol(panelUnit(runIds.flatMap((id) => unitsByRun.get(id) ?? []))) ?? null;
    const visible = matching.filter((grid) => units === 'warn' || plottedUnit(grid) === majority);
    const hasChannels = visible.some(({ panel }) => panel.source_kind === 'timeseries');
    return visible.map((grid, index): CohortPanel => {
      const { frame, unit_symbol: unit, source_kind } = grid.panel;
      const anchor = frame === 'anchor_relative' ? comparison.event_alignment : null;
      const anchorKind = anchor?.event_kind;
      const anchorLabel = anchor?.label ?? (anchorKind ? humanizeCode(anchorKind) : undefined);
      const label = metricNameWithoutUnit(metric?.variable_display_name ?? metricCode, unit);
      const tolerance = Math.max(
        0,
        ...grid.times.slice(1).map((time, i) => (time - grid.times[i]) / 2)
      );
      const series = byPanel
        .get(grid.panel_id)!
        .map((line) => meanSeries(line, grid, byTreatment.get(line.treatment_id)!, tolerance));
      const excluded = matching
        .filter((other) => plottedUnit(other) !== plottedUnit(grid))
        .flatMap((other) =>
          byPanel.get(other.panel_id)!.map(({ treatment_id }) => ({
            runId: treatment_id,
            runName: byTreatment.get(treatment_id)!.name,
            unit: other.panel.unit_symbol,
          }))
        );
      return {
        code: index === 0 ? metricCode : grid.panel_id,
        metricCode,
        name: source_kind === 'assay' && hasChannels ? withSuffix(label, 'assay') : label,
        unit,
        coordinateKey: frame,
        coordinateLabel: anchorLabel ? `Hours from ${anchorLabel}` : frameAxisName(frame),
        anchorLabel,
        alignmentOrigin: frame === 'anchor_relative' ? 0 : undefined,
        canUseRunAnnotations: frame === 'anchor_relative',
        series,
        excluded,
        converted: [],
        yDomain: numericExtent(
          series.flatMap(({ samples }) =>
            samples.flatMap(({ value }) => (value === null ? [] : [value]))
          )
        ),
        offline: false,
      };
    });
  });
}
