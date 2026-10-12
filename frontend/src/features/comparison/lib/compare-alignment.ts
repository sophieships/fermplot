import { clockLabel } from '@/components/charts/metric-panel-option';
import { frameAxisName } from '@/lib/series-identity';
import type { RunComparisonRequest, RunComparisonSeries } from '@/lib/validation/runs.schema';
import type { CohortPanel } from './compare-cohort';

export type CompareAlignment = 'inoculation' | 'induction' | 'clock';

export const DEFAULT_COMPARE_ALIGNMENT: CompareAlignment = 'inoculation';

export interface CompareAlignmentOption {
  id: CompareAlignment;
  label: string;
  eventAnchor: string | null;
}

export const COMPARE_ALIGNMENTS: readonly CompareAlignmentOption[] = [
  { id: 'inoculation', label: 'Align to inoculation', eventAnchor: 'inoculation' },
  { id: 'induction', label: 'Align to induction', eventAnchor: 'induction' },
  { id: 'clock', label: 'Clock time', eventAnchor: null },
];

export function compareAlignmentOption(id: CompareAlignment): CompareAlignmentOption {
  const option = COMPARE_ALIGNMENTS.find((entry) => entry.id === id);
  if (!option) throw new Error(`unknown compare alignment: ${id}`);
  return option;
}

/** The alignment in `?align=`. Pre-redesign values still map: `relative` → elapsed from start, `absolute` → clock time. */
export function parseCompareAlignment(value: string | null): CompareAlignment {
  const known = COMPARE_ALIGNMENTS.find((entry) => entry.id === value);
  if (known) return known.id;
  if (value === 'absolute') return 'clock';
  return DEFAULT_COMPARE_ALIGNMENT;
}

export function alignmentRequestFields(
  alignment: CompareAlignment
): Pick<RunComparisonRequest, 'alignment' | 'event_anchor'> {
  const option = compareAlignmentOption(alignment);
  if (option.eventAnchor === null) return { alignment: 'absolute' };
  // `relative`, not `absolute`: the anchor rewrites `time_hours`, and `absolute` would read `ts_utc` and undo it.
  return { alignment: 'relative', event_anchor: option.eventAnchor };
}

export function alignmentAxisMode(alignment: CompareAlignment): 'relative' | 'clock' {
  return alignment === 'clock' ? 'clock' : 'relative';
}

/** The shared x span as words. Clock mode plots hours since the epoch, so it prints two dates, never "496395–496563 h". */
export function alignmentWindowLabel(
  alignment: CompareAlignment,
  xDomain: readonly [number, number]
): string {
  if (alignmentAxisMode(alignment) === 'clock') {
    return `${clockLabel(xDomain[0], 0)} – ${clockLabel(xDomain[1], 0)}`;
  }
  return `${Math.round(xDomain[0])}–${Math.round(xDomain[1])} h`;
}

/** The one frame every returned series is in, or null when none came back or they disagree. */
export function returnedSeriesFrame(
  series: readonly RunComparisonSeries[]
): Pick<RunComparisonSeries, 'frame' | 'anchor_event_type'> | null {
  const first = series[0];
  if (!first) return null;
  const single = series.every(
    (entry) => entry.frame === first.frame && entry.anchor_event_type === first.anchor_event_type
  );
  return single ? { frame: first.frame, anchor_event_type: first.anchor_event_type ?? null } : null;
}

/** The axis words for the frame the response returned; the control's own words are the fallback. */
export function seriesFrameAxisNote(
  frame: Pick<RunComparisonSeries, 'frame' | 'anchor_event_type'> | null,
  alignment: CompareAlignment
): string {
  if (frame === null) return alignmentAxisNote(alignment);
  if (frame.frame === 'absolute') return 'wall-clock time, so each run sits where it happened';
  if (frame.frame === 'run_relative') return 'elapsed hours from each run’s own start';
  return `elapsed hours from each run’s own ${frame.anchor_event_type}`;
}

export function alignmentAxisNote(alignment: CompareAlignment): string {
  switch (alignment) {
    case 'induction':
      return 'elapsed hours from each run’s own induction';
    case 'clock':
      return 'wall-clock time, so each run sits where it happened';
    default:
      return 'elapsed hours from inoculation';
  }
}

/** The x-axis title for a panel: the frame its series came back in. */
export function cohortPanelXAxisName(panel: CohortPanel | undefined): string | undefined {
  const view = panel?.series[0]?.descriptor.view;
  return view ? frameAxisName(view.frame, view.anchor_event_type) : undefined;
}
