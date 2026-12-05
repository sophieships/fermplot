import { z } from 'zod';
import { clockLabel } from '@/components/charts/metric-panel-option';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { countLabel } from '@/lib/count-label';
import { humanizeCode } from '@/lib/status';
import type { RunComparisonRequest } from '@/lib/validation/runs.schema';

export function eventTypeKey(value: string): string {
  return value.replace(/^[ \t\n\r\f\v]+|[ \t\n\r\f\v]+$/g, '').toLowerCase();
}

export const CompareAlignmentSchema = z.union([
  z.enum(['inoculation', 'induction', 'elapsed', 'clock']),
  z.custom<`event:${string}`>(
    (value) =>
      typeof value === 'string' &&
      value.startsWith('event:') &&
      value.length > 'event:'.length &&
      value.slice('event:'.length) === eventTypeKey(value.slice('event:'.length))
  ),
]);

export type CompareAlignment = z.infer<typeof CompareAlignmentSchema>;

export const DEFAULT_COMPARE_ALIGNMENT: CompareAlignment = 'inoculation';

export interface CompareAlignmentOption {
  id: CompareAlignment;
  label: string;
  axis: 'relative' | 'clock';
  eventAnchor: string | null;
}

export function compareAlignmentOption(id: CompareAlignment): CompareAlignmentOption {
  if (id === 'elapsed' || id === 'clock') {
    return {
      id,
      label: id === 'clock' ? 'Clock time' : 'Elapsed time',
      axis: id === 'clock' ? 'clock' : 'relative',
      eventAnchor: null,
    };
  }
  const eventAnchor = id === 'inoculation' || id === 'induction' ? id : id.slice('event:'.length);
  const label = `Align to ${(humanizeCode(eventAnchor) || eventAnchor).toLowerCase()}`;
  return { id, label, axis: 'relative', eventAnchor };
}

export function eventAlignmentId(eventType: string): CompareAlignment {
  return eventType === 'inoculation' || eventType === 'induction'
    ? eventType
    : `event:${eventType}`;
}

export function compareAlignmentChoices(
  current: CompareAlignment,
  events: RunComparisonResponse['events']
): { id: CompareAlignment; label: string }[] {
  const coverage = new Map<string, { recorded: number; timed: number }>();
  for (const runEvents of Object.values(events)) {
    const forRun = new Map<string, boolean>();
    for (const event of runEvents) {
      const key = eventTypeKey(event.event_type);
      if (key) forRun.set(key, Boolean(forRun.get(key) || event.event_ts_utc));
    }
    for (const [key, timed] of forRun) {
      const count = coverage.get(key) ?? { recorded: 0, timed: 0 };
      count.recorded += 1;
      count.timed += Number(timed);
      coverage.set(key, count);
    }
  }
  const choices = [...coverage]
    .map(([eventType, count]) => {
      const id = eventAlignmentId(eventType);
      const { label } = compareAlignmentOption(id);
      const partial = count.recorded === count.timed ? '' : `, ${count.timed} timed`;
      return { id, label: `${label} · ${countLabel(count.recorded, 'run')}${partial}` };
    })
    .sort((left, right) => left.label.localeCompare(right.label));
  if (
    current !== 'elapsed' &&
    current !== 'clock' &&
    !choices.some((choice) => choice.id === current)
  ) {
    choices.unshift({ id: current, label: compareAlignmentOption(current).label });
  }
  return [...choices, compareAlignmentOption('elapsed'), compareAlignmentOption('clock')];
}

export function parseCompareAlignment(value: string | null): CompareAlignment {
  if (value === 'relative') return 'elapsed';
  if (value === 'absolute') return 'clock';
  const parsed = CompareAlignmentSchema.safeParse(value);
  return parsed.success ? parsed.data : DEFAULT_COMPARE_ALIGNMENT;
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
