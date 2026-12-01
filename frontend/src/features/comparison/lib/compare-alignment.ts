import { clockLabel } from '@/components/charts/metric-panel-option';
import type { RunComparisonRequest } from '@/lib/validation/runs.schema';

export const COMPARE_ALIGNMENT_IDS = ['inoculation', 'induction', 'elapsed', 'clock'] as const;

export type CompareAlignment = (typeof COMPARE_ALIGNMENT_IDS)[number];

export const DEFAULT_COMPARE_ALIGNMENT: CompareAlignment = 'inoculation';

export interface CompareAlignmentOption {
  id: CompareAlignment;
  label: string;
  axis: 'relative' | 'clock';
  eventAnchor: string | null;
}

export const COMPARE_ALIGNMENTS: readonly CompareAlignmentOption[] = [
  {
    id: 'inoculation',
    label: 'Align to inoculation',
    axis: 'relative',
    eventAnchor: 'inoculation',
  },
  { id: 'induction', label: 'Align to induction', axis: 'relative', eventAnchor: 'induction' },
  { id: 'elapsed', label: 'Elapsed time', axis: 'relative', eventAnchor: null },
  { id: 'clock', label: 'Clock time', axis: 'clock', eventAnchor: null },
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
  if (value === 'relative') return 'elapsed';
  if (value === 'absolute') return 'clock';
  return DEFAULT_COMPARE_ALIGNMENT;
}

export function alignmentRequestFields(
  alignment: CompareAlignment
): Pick<RunComparisonRequest, 'alignment' | 'event_anchor'> {
  const option = compareAlignmentOption(alignment);
  if (option.axis === 'clock') return { alignment: 'absolute' };
  if (option.eventAnchor === null) return { alignment: 'relative' };
  // `relative`, not `absolute`: the anchor rewrites `times`, and `absolute` would read `timestamps` and undo it.
  return { alignment: 'relative', event_anchor: option.eventAnchor };
}

export function alignmentAxisMode(alignment: CompareAlignment): 'relative' | 'clock' {
  return compareAlignmentOption(alignment).axis;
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
