import { clockLabel } from '@/components/charts/metric-panel-option';
import type { RunComparisonRequest } from '@/lib/validation/runs.schema';

/**
 * Time alignment, named by what it means rather than by how it is requested (#569).
 *
 * What shipped was "Absolute | Relative" defaulting to Absolute — two words that say
 * nothing about fermentation, and a default under which six runs started on six different
 * days render as six disconnected islands. The reader's question is "line these up at the
 * same moment of the process", and there are exactly three answers to it.
 *
 * Each maps onto the fields `POST /runs/compare` already has: `alignment` chooses which x
 * the response is read on, and `event_anchor` re-times every point against that run's own
 * event (`backend/app/api/endpoints/runs.py`, `anchor_by_run`).
 */

export type CompareAlignment = 'inoculation' | 'induction' | 'clock';

export const DEFAULT_COMPARE_ALIGNMENT: CompareAlignment = 'inoculation';

export interface CompareAlignmentOption {
  id: CompareAlignment;
  label: string;
  /** One line in the Select, saying what the choice does to the x axis. */
  description: string;
  /** The run event t = 0 is measured from, or null for wall-clock time. */
  eventAnchor: string | null;
}

export const COMPARE_ALIGNMENTS: readonly CompareAlignmentOption[] = [
  {
    id: 'inoculation',
    label: 'Align to inoculation',
    description: 'Elapsed hours from each run’s own inoculation.',
    eventAnchor: 'inoculation',
  },
  {
    id: 'induction',
    label: 'Align to induction',
    description: 'Re-zeroes each run at its own induction, so t = 0 is the same act.',
    eventAnchor: 'induction',
  },
  {
    id: 'clock',
    label: 'Clock time',
    description: 'Real timestamps, so runs sit where they happened.',
    eventAnchor: null,
  },
];

export function compareAlignmentOption(id: CompareAlignment): CompareAlignmentOption {
  const option = COMPARE_ALIGNMENTS.find((entry) => entry.id === id);
  if (!option) throw new Error(`unknown compare alignment: ${id}`);
  return option;
}

/**
 * The alignment named in `?align=`, or the default.
 *
 * The two values the pre-redesign URL used are read as the alignment they were asking
 * for, so a link someone already sent still opens on a comparable axis: `relative` was
 * elapsed hours from the run's start, and `absolute` was wall-clock time.
 */
export function parseCompareAlignment(value: string | null): CompareAlignment {
  const known = COMPARE_ALIGNMENTS.find((entry) => entry.id === value);
  if (known) return known.id;
  if (value === 'absolute') return 'clock';
  return DEFAULT_COMPARE_ALIGNMENT;
}

/** The request fields an alignment becomes. */
export function alignmentRequestFields(
  alignment: CompareAlignment
): Pick<RunComparisonRequest, 'alignment' | 'event_anchor'> {
  const option = compareAlignmentOption(alignment);
  if (option.eventAnchor === null) return { alignment: 'absolute' };
  // Relative, not absolute: the anchor rewrites `time_hours`, and `absolute` would read
  // the untouched `ts_utc` back off the same response and undo the alignment.
  return { alignment: 'relative', event_anchor: option.eventAnchor };
}

/** How the x axis is read: elapsed hours from the anchor, or wall-clock time. */
export function alignmentAxisMode(alignment: CompareAlignment): 'relative' | 'clock' {
  return alignment === 'clock' ? 'clock' : 'relative';
}

/**
 * The shared x span in the words the alignment makes true.
 *
 * Clock mode plots hours *since the Unix epoch*, so rounding the domain and appending "h"
 * read "wall-clock time … 496395–496563 h" — a duration of fifty-six years where the
 * reader asked for two days in August. The epoch origin is exactly what `clockLabel` needs
 * as its zero, so clock mode prints two dates and no unit.
 */
export function alignmentWindowLabel(
  alignment: CompareAlignment,
  xDomain: readonly [number, number]
): string {
  if (alignmentAxisMode(alignment) === 'clock') {
    return `${clockLabel(xDomain[0], 0)} – ${clockLabel(xDomain[1], 0)}`;
  }
  return `${Math.round(xDomain[0])}–${Math.round(xDomain[1])} h`;
}

/** What the axis footnote calls t = 0. */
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
