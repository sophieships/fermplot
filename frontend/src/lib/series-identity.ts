import type { components } from './api/generated/openapi';
import { humanizeCode } from './status';
import type { ObservationOrigin, SeriesFrame } from './validation/series.schema';

export type SeriesDescriptor = components['schemas']['SeriesDescriptor'];

export function descriptorIdentity(descriptor: SeriesDescriptor): string {
  const { acquisition, ...meaning } = descriptor;
  return JSON.stringify({
    ...meaning,
    acquisition: {
      id: acquisition.id,
      run_id: acquisition.run_id,
      source_kind: acquisition.source_kind,
      identity_status: acquisition.identity_status,
      native_origin: acquisition.native_origin,
    },
  });
}

/** The instrument, channel and replicate labels, or null when the acquisition carries none. */
export function acquisitionDetailLabel(acquisition: {
  instrument_label?: string | null;
  channel_label?: string | null;
  technical_replicate_label?: string | null;
}): string | null {
  const labels = [
    acquisition.instrument_label,
    acquisition.channel_label,
    acquisition.technical_replicate_label,
  ].filter(Boolean);
  return labels.length ? labels.join(' · ') : null;
}

export function observationOriginLabel(origin: ObservationOrigin): string {
  switch (origin.kind) {
    case 'source_cell':
      return `Uploaded file · row ${origin.row_index} · ${origin.column_name}`;
    case 'assay_result':
      return 'Uploaded file · sample';
    case 'manual_entry':
      return 'Manual entry';
  }
}

export function seriesCoordinateKey(descriptor: SeriesDescriptor): string {
  const { view, acquisition } = descriptor;
  if (view.frame === 'absolute') return 'absolute';
  if (view.frame === 'anchor_relative')
    return JSON.stringify(['anchor_relative', view.anchor_event_type]);
  if (view.run_origin_ts_utc != null) return 'run_relative';
  const origin = acquisition.native_origin;
  if (origin.kind === 'source_relative')
    return JSON.stringify(['source_relative', origin.data_source_id]);
  if (origin.kind === 'sample_collection')
    return JSON.stringify(['sample_collection', acquisition.run_id]);
  if (origin.kind === 'manual_entry') return JSON.stringify(['manual_entry', origin.entry_id]);
  return JSON.stringify(['unlocated', acquisition.id]);
}

export function seriesCoordinateLabel(descriptor: SeriesDescriptor): string {
  const { view, acquisition } = descriptor;
  if (view.frame === 'absolute') return 'Clock time';
  if (view.frame === 'anchor_relative') return `Hours from ${view.anchor_event_type}`;
  if (view.run_origin_ts_utc != null) return 'Hours from the persisted run origin';
  const origin = acquisition.native_origin;
  if (origin.kind === 'source_relative')
    return 'Source-relative hours (uploaded file)';
  if (origin.kind === 'sample_collection') return 'Sample-relative hours';
  if (origin.kind === 'manual_entry') return 'Manual-entry hours';
  return 'Native hours · no persisted run origin';
}

/** What the x axis measures, in the reader's words rather than the stored frame. */
export function frameAxisName(frame: SeriesFrame, anchorEventType?: string | null): string {
  if (frame === 'absolute') return 'Clock time';
  if (frame === 'anchor_relative' && anchorEventType) {
    return `Hours from ${(humanizeCode(anchorEventType) || anchorEventType).toLowerCase()}`;
  }
  return 'Elapsed hours';
}

export function seriesClockOriginMs(descriptor: SeriesDescriptor): number | null {
  const { view } = descriptor;
  const timestamp = view.frame === 'anchor_relative' ? view.anchor_ts_utc : view.run_origin_ts_utc;
  if (view.frame === 'absolute') return 0;
  if (timestamp == null) return null;
  const value = Date.parse(timestamp);
  return Number.isFinite(value) ? value : null;
}

export function seriesCanUseRunAnnotations(descriptor: SeriesDescriptor): boolean {
  return descriptor.view.frame !== 'run_relative' || descriptor.view.run_origin_ts_utc != null;
}

/**
 * The key one plotted assay marker group is drawn and coloured under. Each manual entry is
 * its own acquisition (`docs/contracts/source-interpretation.md`), so keyed by acquisition a
 * run's three glucose entries drew three one-point panels (#1265). Manual entries that agree
 * on metric, unit, basis, catalogue and frame share a key. The method is left out: each entry
 * records its own, and the issue's three entries (HPLC, YSI, none) are one analyte's series;
 * each point carries its method in its observation label instead. Entries without a shared
 * coordinate frame stay apart through the coordinate key.
 */
export function assayPlotKey(descriptor: SeriesDescriptor): string {
  const { acquisition, ...meaning } = descriptor;
  if (acquisition.native_origin.kind !== 'manual_entry')
    return `assay:${descriptorIdentity(descriptor)}`;
  return `assay:${JSON.stringify({
    ...meaning,
    method: undefined,
    acquisition: {
      run_id: acquisition.run_id,
      source_kind: acquisition.source_kind,
      native_origin: 'manual_entry',
    },
    coordinate: seriesCoordinateKey(descriptor),
  })}`;
}

function acquisitionKindLabel(acquisition: SeriesDescriptor['acquisition']): string {
  if (acquisition.native_origin.kind === 'manual_entry') return 'manual';
  return acquisition.source_kind === 'assay' ? 'assay' : 'online';
}

/**
 * What tells two acquisitions of one metric apart in a panel title (#819). Recorded labels
 * (instrument, channel, replicate) come first, but ingestion rarely records any, so the
 * source kind separates manual entries, an imported assay and an online series, and
 * unlabelled acquisitions of one kind are numbered in plot order. The acquisition id stays
 * in the title tooltip only.
 */
export function acquisitionTitleSuffixes(
  acquisitions: readonly SeriesDescriptor['acquisition'][]
): string[] {
  const kinds = new Set(acquisitions.map(acquisitionKindLabel));
  const bases = acquisitions.map((acquisition) =>
    [
      acquisition.instrument_label,
      acquisition.channel_label,
      acquisition.technical_replicate_label,
      kinds.size > 1 ? acquisitionKindLabel(acquisition) : null,
    ]
      .filter(Boolean)
      .join(' · ')
  );
  const shared = new Map<string, number>();
  for (const base of bases) shared.set(base, (shared.get(base) ?? 0) + 1);
  const ordinals = new Map<string, number>();
  return bases.map((base) => {
    if ((shared.get(base) ?? 0) < 2) return base;
    const ordinal = (ordinals.get(base) ?? 0) + 1;
    ordinals.set(base, ordinal);
    return base ? `${base} ${ordinal}` : `acquisition ${ordinal}`;
  });
}

/**
 * The `acquisitionTitleSuffixes` suffix for each entry whose metric has more than one
 * acquisition among the entries, and an empty string for the rest.
 */
export function acquisitionNameSuffixes(
  entries: readonly { metricCode: string; descriptor: SeriesDescriptor }[]
): string[] {
  const byMetric = new Map<string, number[]>();
  entries.forEach((entry, index) =>
    byMetric.set(entry.metricCode, [...(byMetric.get(entry.metricCode) ?? []), index])
  );
  const suffixes = entries.map(() => '');
  for (const indexes of byMetric.values()) {
    const acquisitions = new Map(
      indexes.map((index) => {
        const acquisition = entries[index].descriptor.acquisition;
        return [acquisition.id, acquisition] as const;
      })
    );
    if (acquisitions.size < 2) continue;
    const titles = acquisitionTitleSuffixes([...acquisitions.values()]);
    const byId = new Map([...acquisitions.keys()].map((id, position) => [id, titles[position]]));
    for (const index of indexes)
      suffixes[index] = byId.get(entries[index].descriptor.acquisition.id) ?? '';
  }
  return suffixes;
}

export function withSuffix(name: string, suffix: string): string {
  return suffix ? `${name} · ${suffix}` : name;
}

/** Colour slots for a chart's plotted series and the metrics that select them. */
export interface SeriesColorSlots {
  /** By variable `series_id` or `assayPlotKey`. */
  series: ReadonlyMap<string, number>;
  /** A metric takes the slot of its first plotted series. */
  metric: ReadonlyMap<string, number>;
}

/**
 * The one colour assignment chips, panels and the overlay share (#1266): each plotted series
 * takes its position in `series`, so the order the caller plots is the order colours follow.
 */
export function seriesColorSlots(
  series: readonly { key: string; metricCode: string }[]
): SeriesColorSlots {
  const bySeries = new Map<string, number>();
  const byMetric = new Map<string, number>();
  for (const entry of series) {
    if (bySeries.has(entry.key)) continue;
    bySeries.set(entry.key, bySeries.size);
    if (!byMetric.has(entry.metricCode)) byMetric.set(entry.metricCode, bySeries.get(entry.key)!);
  }
  return { series: bySeries, metric: byMetric };
}
