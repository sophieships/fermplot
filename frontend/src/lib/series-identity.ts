import { humanizeCode } from './status';
import type { ObservationOrigin, SeriesDescriptor, SeriesFrame } from './validation/series.schema';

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
  instrument_label: string | null;
  channel_label: string | null;
  technical_replicate_label: string | null;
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
  if (view.run_origin_ts_utc !== null) return 'run_relative';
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
  if (view.frame === 'absolute') return 'UTC clock';
  if (view.frame === 'anchor_relative') return `Hours from ${view.anchor_event_type}`;
  if (view.run_origin_ts_utc !== null) return 'Hours from the persisted run origin';
  const origin = acquisition.native_origin;
  if (origin.kind === 'source_relative')
    return 'Source-relative hours (uploaded file)';
  if (origin.kind === 'sample_collection') return 'Sample-relative hours';
  if (origin.kind === 'manual_entry') return 'Manual-entry hours';
  return 'Native hours · no persisted run origin';
}

/** What the x axis measures, in the reader's words rather than the stored frame. */
export function frameAxisName(frame: SeriesFrame, anchorEventType: string | null): string {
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
  if (timestamp === null) return null;
  const value = Date.parse(timestamp);
  return Number.isFinite(value) ? value : null;
}

export function seriesCanUseRunAnnotations(descriptor: SeriesDescriptor): boolean {
  return descriptor.view.frame !== 'run_relative' || descriptor.view.run_origin_ts_utc !== null;
}
