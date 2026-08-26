import type { MetricPanelAssayPoint } from '@/components/charts/metric-panel-option';
import { metricNameWithoutUnit } from '@/features/runs/lib/plottable-metrics';
import { numericExtent } from '@/lib/numeric-extent';
import { formatUnitSymbol } from '@/lib/units';
import type { Quality } from '@/lib/validation/common.schema';
import type { RunComparisonResponse, RunComparisonSeries } from '@/lib/validation/runs.schema';
import type { UnitReconciliation } from '../hooks/use-comparison-params';
import { runSlotIsDashed } from './run-color-slots';

/**
 * The comparison response, resolved into what a cohort panel draws (#569).
 *
 * The whole of Compare's arithmetic lives here rather than in the view: which runs a
 * strict-unit panel may plot, what extent they share, how many points survived
 * decimation, and what the panel may honestly claim about all three. None of it needs a
 * chart or a stylesheet, and all of it is the part that can be wrong.
 */

const MS_PER_HOUR = 3_600_000;

/** One recorded value, with the flag the server attached to it. */
export interface CohortSample {
  hours: number;
  value: number | null;
  quality: Quality;
}

/** One run's curve on one panel. */
export interface CohortRunSeries {
  runId: string;
  runName: string;
  slot: number;
  dashed: boolean;
  samples: CohortSample[];
  /** `[x, value]` for the chart, in the same order. */
  points: [number, number | null][];
  /**
   * The same readings as discrete marks, for a metric the reference calls an offline
   * assay.
   *
   * An assay is a handful of results a technician entered, not a curve an instrument
   * logged, and the difference is worth drawing: the line joins them so the trend is
   * readable, and the marks say how few of them there are. Empty for a process variable,
   * where hundreds of markers would be a band rather than points.
   */
  assayPoints: MetricPanelAssayPoint[];
  /** The unit this run stores the metric in, which is not always the panel's. */
  unit: string | null;
  pointCount: number;
  /** Before decimation. `original_point_count` when the server sends it (#563). */
  originalPointCount: number;
  downsampled: boolean;
}

/** A run kept off a panel because its stored unit is not the panel's. */
export interface CohortExclusion {
  runId: string;
  runName: string;
  /** What that run reports instead — printed in the footnote and in its table cell. */
  unit: string | null;
}

export interface CohortPanel {
  code: string;
  name: string;
  /** The unit the panel is drawn in: the one most of the cohort stores the metric in. */
  unit: string | null;
  series: CohortRunSeries[];
  /** Strict-mode exclusions, named in the footnote and in the table. */
  excluded: CohortExclusion[];
  /** Runs plotted despite a different stored unit, under warn. */
  converted: CohortExclusion[];
  /** The extent every plotted run shares, or null when the panel has no numbers. */
  yDomain: [number, number] | null;
  /** Offline results have no curve to decimate, and the footnote says so instead. */
  offline: boolean;
}

/** What `x` a point is plotted at, which is the alignment's question. */
export type CohortAxisMode = 'relative' | 'clock';

/**
 * Hours since the Unix epoch, which is what clock mode plots.
 *
 * The panel's x axis is a value axis of hours either way — "clock time is a label swap,
 * never a second axis" — so wall-clock mode keeps the same axis and moves the origin to
 * the epoch. `panelXAxisLabel` with a zero `runStartMs` then prints the real date.
 */
function clockHours(timestamp: string | null | undefined): number | null {
  if (!timestamp) return null;
  const at = Date.parse(timestamp);
  return Number.isFinite(at) ? at / MS_PER_HOUR : null;
}

function seriesSamples(series: RunComparisonSeries, mode: CohortAxisMode): CohortSample[] {
  const samples: CohortSample[] = [];
  for (const point of series.points) {
    const hours = mode === 'clock' ? clockHours(point.ts_utc) : point.time_hours;
    // In clock mode a point with no timestamp cannot be placed at all; dropping it is
    // what the alignment fallback then notices, rather than plotting it at hour zero.
    if (hours === null || !Number.isFinite(hours)) continue;
    samples.push({ hours, value: point.value, quality: point.quality });
  }
  return samples;
}

/**
 * The unit a panel is drawn in: the one the most runs store the metric in.
 *
 * Majority rather than "the first run's", so adding one mis-mapped run to a cohort of six
 * does not redraw the panel in that run's unit and exclude the other five. Ties go to
 * cohort order, which is the order the reader added them.
 */
export function panelUnit(units: readonly (string | null)[]): string | null {
  const counts = new Map<string, { unit: string | null; count: number; first: number }>();
  units.forEach((unit, index) => {
    const key = formatUnitSymbol(unit) ?? '';
    const entry = counts.get(key);
    if (entry) entry.count += 1;
    else counts.set(key, { unit, count: 1, first: index });
  });
  let best: { unit: string | null; count: number; first: number } | null = null;
  for (const entry of counts.values()) {
    if (
      !best ||
      entry.count > best.count ||
      (entry.count === best.count && entry.first < best.first)
    ) {
      best = entry;
    }
  }
  return best?.unit ?? null;
}

function sameUnit(left: string | null, right: string | null): boolean {
  return (formatUnitSymbol(left) ?? '') === (formatUnitSymbol(right) ?? '');
}

/**
 * A y extent rounded out to a whole tick step, so the shared domain has round labels.
 *
 * An exact union extent is a fine domain and an ugly axis: three ticks over
 * `[0.273, 24.881]` land on numbers nobody wrote down. Expanding to the nearest 1/2/5 ×
 * 10ⁿ below and above gives the same reading with labels a reader can say out loud, and
 * it is the design's "rounded to the tick step".
 */
export function niceExtent(extent: [number, number] | null, ticks = 3): [number, number] | null {
  if (!extent) return null;
  const [min, max] = extent;
  if (!Number.isFinite(min) || !Number.isFinite(max)) return null;
  if (min === max) {
    // A flat series has no extent of its own; 10% either side is a band it is visible in.
    const pad = Math.abs(min) > 0 ? Math.abs(min) * 0.1 : 1;
    return [min - pad, max + pad];
  }
  const rough = (max - min) / ticks;
  const magnitude = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10]
    .map((factor) => factor * magnitude)
    .find((candidate) => candidate >= rough);
  if (!step || !Number.isFinite(step)) return extent;
  return [Math.floor(min / step) * step, Math.ceil(max / step) * step];
}

export interface CohortPanelInput {
  comparison: RunComparisonResponse;
  /** The plotted metric codes, in chip order — which is also panel order. */
  metricCodes: readonly string[];
  /** The cohort, in the order the strip shows it. */
  runIds: readonly string[];
  runSlots: ReadonlyMap<string, number>;
  runNames: ReadonlyMap<string, string>;
  units: UnitReconciliation;
  mode: CohortAxisMode;
  /** Metric codes the reference calls offline assays: points, not curves. */
  offlineCodes: ReadonlySet<string>;
}

/** One panel per plotted metric, each holding every cohort run that may be drawn on it. */
export function cohortPanels(input: CohortPanelInput): CohortPanel[] {
  const { comparison, metricCodes, runIds, runSlots, runNames, units, mode } = input;
  const byMetric = new Map<string, RunComparisonSeries[]>();
  for (const series of comparison.series) {
    byMetric.set(series.variable_name, [...(byMetric.get(series.variable_name) ?? []), series]);
  }
  const displayNames = new Map(
    comparison.metrics.map((metric) => [metric.variable_name, metric.variable_display_name])
  );
  const runOrder = new Map(runIds.map((runId, index) => [runId, index]));

  return metricCodes.map((code) => {
    const entries = (byMetric.get(code) ?? [])
      .filter((series) => runOrder.has(series.run_id))
      .sort((left, right) => (runOrder.get(left.run_id) ?? 0) - (runOrder.get(right.run_id) ?? 0));
    const unit = panelUnit(entries.map((series) => series.unit ?? null));
    const rawName = displayNames.get(code) ?? entries[0]?.variable_display_name ?? code;

    const series: CohortRunSeries[] = [];
    const excluded: CohortExclusion[] = [];
    const converted: CohortExclusion[] = [];

    for (const entry of entries) {
      const runName = runNames.get(entry.run_id) ?? entry.run_id;
      const matches = sameUnit(entry.unit ?? null, unit);
      if (!matches && units === 'strict') {
        excluded.push({ runId: entry.run_id, runName, unit: entry.unit ?? null });
        continue;
      }
      if (!matches) converted.push({ runId: entry.run_id, runName, unit: entry.unit ?? null });
      const slot = runSlots.get(entry.run_id) ?? 0;
      const samples = seriesSamples(entry, mode);
      const offline = input.offlineCodes.has(code);
      series.push({
        runId: entry.run_id,
        runName,
        slot,
        dashed: runSlotIsDashed(slot),
        samples,
        points: samples.map((sample) => [sample.hours, sample.value]),
        assayPoints: offline
          ? samples.flatMap((sample) =>
              sample.value === null || !Number.isFinite(sample.value)
                ? []
                : [{ hours: sample.hours, value: sample.value, quality: sample.quality }]
            )
          : [],
        unit: entry.unit ?? null,
        pointCount: samples.length,
        originalPointCount: entry.original_point_count ?? entry.point_count,
        downsampled: entry.downsampled,
      });
    }

    const values = series.flatMap((entry) =>
      entry.samples.flatMap((sample) =>
        sample.value !== null && Number.isFinite(sample.value) ? [sample.value] : []
      )
    );

    return {
      code,
      name: metricNameWithoutUnit(rawName, unit),
      unit,
      series,
      excluded,
      converted,
      // The union of the *plotted* runs: a strict-mode exclusion is not on the panel, and
      // an extent that included it would leave the panel scaled to a curve nobody sees.
      yDomain: niceExtent(numericExtent(values)),
      offline: input.offlineCodes.has(code),
    };
  });
}

/**
 * The x span every panel shares: the cohort's longest run.
 *
 * One domain on every panel is what makes the grid one figure — a shared cursor means one
 * t only if one t is the same place everywhere — and each run's line simply stops at its
 * own duration rather than being stretched to fill it.
 */
export function cohortXDomain(panels: readonly CohortPanel[]): [number, number] | null {
  const hours = panels.flatMap((panel) =>
    panel.series.flatMap((entry) => entry.samples.map((sample) => sample.hours))
  );
  return numericExtent(hours);
}

/**
 * What a panel may honestly say about its own completeness.
 *
 * The design's sentence is per run ("showing 800 of 5,214 points per run"), which is only
 * true when the cohort agrees; a cohort of runs of different lengths does not, and
 * claiming it would misstate every run but one. So the per-run form is used when the
 * counts match and a cohort-wide total otherwise.
 */
export function cohortPanelFootnote(panel: CohortPanel): string {
  const runs = panel.series.length;
  if (runs === 0) return 'no runs plotted';
  if (panel.offline) {
    const points = panel.series.reduce((total, entry) => total + entry.pointCount, 0);
    return `showing ${points.toLocaleString()} assay points across ${runs.toLocaleString()} runs · offline, no downsampling`;
  }

  const shown = panel.series.map((entry) => entry.pointCount);
  const original = panel.series.map((entry) => entry.originalPointCount);
  const decimated = panel.series.some((entry) => entry.downsampled);
  const uniform = new Set(shown).size === 1 && new Set(original).size === 1;

  if (!decimated) {
    return uniform
      ? `showing ${shown[0].toLocaleString()} points per run`
      : `showing ${shown.reduce((a, b) => a + b, 0).toLocaleString()} points across ${runs.toLocaleString()} runs`;
  }
  return uniform
    ? `showing ${shown[0].toLocaleString()} of ${original[0].toLocaleString()} points per run · extrema preserved`
    : `showing ${shown.reduce((a, b) => a + b, 0).toLocaleString()} of ${original.reduce((a, b) => a + b, 0).toLocaleString()} points across ${runs.toLocaleString()} runs · extrema preserved`;
}

/**
 * The sentence a panel adds when unit reconciliation changed what it drew.
 *
 * Named runs, not a count: "1 run excluded" leaves the reader checking six chips to find
 * out which one, and the whole point of naming it here is that the answer is in the panel
 * that is missing a curve.
 */
export function cohortUnitNote(panel: CohortPanel, units: UnitReconciliation): string | null {
  const affected = units === 'strict' ? panel.excluded : panel.converted;
  if (affected.length === 0) return null;
  const named = affected
    .map((entry) => `${entry.runName} reports ${formatUnitSymbol(entry.unit) ?? 'no unit'}`)
    .join(', ');
  return units === 'strict'
    ? `${affected.length} run${affected.length === 1 ? '' : 's'} excluded: ${named}`
    : // Nothing is converted, because nothing in fermPlot converts units: the endpoint
      // refuses (`unsafe_conversion`) and the stored value is the record. Warn plots them
      // as stored and says so, which is the only honest reading of "marks the series".
      `plotted as stored, not converted: ${named}`;
}

/** The value a run's series carries at the cursor, and how it was flagged. */
export function sampleAtHours(
  samples: readonly CohortSample[],
  hours: number
): CohortSample | null {
  if (samples.length === 0) return null;
  let best = samples[0];
  let bestDistance = Math.abs(samples[0].hours - hours);
  for (const sample of samples) {
    const distance = Math.abs(sample.hours - hours);
    if (distance < bestDistance) {
      best = sample;
      bestDistance = distance;
    }
  }
  return best;
}
