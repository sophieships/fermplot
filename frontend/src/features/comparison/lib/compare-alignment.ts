import { z } from 'zod';
import { clockLabel } from '@/components/charts/metric-panel-option';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { countLabel } from '@/lib/count-label';
import { humanizeCode } from '@/lib/status';
import type { RunComparisonRequest } from '@/lib/validation/runs.schema';
import {
  EVENT_ORDINALS,
  type EventOccurrence,
  EventOccurrenceSchema,
} from '@/lib/validation/series.schema';

export function eventTypeKey(value: string): string {
  return value.replace(/^[ \t\n\r\f\v]+|[ \t\n\r\f\v]+$/g, '').toLowerCase();
}

export const CompareAlignmentSchema = z.union([
  z.enum(['auto', 'inoculation', 'induction', 'elapsed', 'clock']),
  z.custom<`event:${string}`>(
    (value) =>
      typeof value === 'string' &&
      value.startsWith('event:') &&
      value.length > 'event:'.length &&
      value.slice('event:'.length) === eventTypeKey(value.slice('event:'.length))
  ),
]);

export type CompareAlignment = z.infer<typeof CompareAlignmentSchema>;

export const DEFAULT_COMPARE_ALIGNMENT: CompareAlignment = 'auto';

export interface CompareAlignmentOption {
  id: CompareAlignment;
  label: string;
  axis: 'relative' | 'clock';
  eventAnchor: string | null;
}

export function compareAlignmentOption(
  id: CompareAlignment,
  kindLabel?: string
): CompareAlignmentOption {
  if (id === 'auto' || id === 'elapsed' || id === 'clock') {
    return {
      id,
      label: { auto: 'Automatic', elapsed: 'Elapsed time', clock: 'Clock time' }[id],
      axis: id === 'clock' ? 'clock' : 'relative',
      eventAnchor: null,
    };
  }
  const eventAnchor = id === 'inoculation' || id === 'induction' ? id : id.slice('event:'.length);
  const label = `Align to ${kindLabel ?? (humanizeCode(eventAnchor) || eventAnchor).toLowerCase()}`;
  return { id, label, axis: 'relative', eventAnchor };
}

/** The event an aligned comparison counts its hours from, in lower case; null when hours are elapsed time. */
export function anchorEventName(
  comparison: Pick<RunComparisonResponse, 'alignment' | 'event_alignment'> | null | undefined
): string | null {
  if (!comparison || comparison.alignment.mode === 'absolute') return null;
  const { event_kind: kind, occurrence, label } = comparison.event_alignment ?? {};
  if (!kind) return null;
  const name = (humanizeCode(kind) || kind).toLowerCase();
  if (typeof occurrence === 'number') return `occurrence ${occurrence} of ${name}`;
  // The server puts the occurrence in the label only when a run repeats the event.
  return label?.toLowerCase().startsWith(`${occurrence} `) ? `${occurrence} ${name}` : name;
}

export function eventAlignmentId(eventType: string): CompareAlignment {
  return eventType === 'inoculation' || eventType === 'induction'
    ? eventType
    : `event:${eventType}`;
}

export function compareAlignmentChoices(
  current: CompareAlignment,
  events: RunComparisonResponse['events'],
  kinds: readonly { code: string; label: string }[]
): { id: CompareAlignment; label: string }[] {
  const coverage = new Map<string, { recorded: number; timed: number }>();
  for (const runEvents of Object.values(events)) {
    const forRun = new Map<string, boolean>();
    for (const event of runEvents) {
      const key = event.event_kind;
      if (key) forRun.set(key, Boolean(forRun.get(key) || event.event_ts_utc));
    }
    for (const [key, timed] of forRun) {
      const count = coverage.get(key) ?? { recorded: 0, timed: 0 };
      count.recorded += 1;
      count.timed += Number(timed);
      coverage.set(key, count);
    }
  }
  const choices = kinds.flatMap(({ code, label: kindLabel }) => {
    const id = eventAlignmentId(code);
    const count = coverage.get(code);
    const { label } = compareAlignmentOption(id, kindLabel);
    if (!count) return id === current ? [{ id, label }] : [];
    const partial = count.recorded === count.timed ? '' : `, ${count.timed} timed`;
    return [{ id, label: `${label} · ${countLabel(count.recorded, 'run')}${partial}` }];
  });
  if (
    compareAlignmentOption(current).eventAnchor &&
    !choices.some((choice) => choice.id === current)
  ) {
    choices.unshift({ id: current, label: compareAlignmentOption(current).label });
  }
  return [
    compareAlignmentOption('auto'),
    ...choices,
    compareAlignmentOption('elapsed'),
    compareAlignmentOption('clock'),
  ];
}

export function occurrenceChoices(
  kind: string | null,
  events: RunComparisonResponse['events']
): EventOccurrence[] {
  if (kind === null) return [];
  const count = Math.max(
    0,
    ...Object.values(events).map((run) => run.filter((event) => event.event_kind === kind).length)
  );
  if (count < 2) return [];
  return [
    ...Array.from({ length: count }, (_, index) => EVENT_ORDINALS[index] ?? index + 1),
    'last',
  ];
}

export function parseEventOccurrence(value: string | undefined): EventOccurrence | undefined {
  if (!value) return undefined;
  const parsed = EventOccurrenceSchema.safeParse(/^\d+$/.test(value) ? Number(value) : value);
  return parsed.success ? parsed.data : undefined;
}

export function parseCompareAlignment(value: string | null): CompareAlignment {
  if (value === 'relative') return 'elapsed';
  if (value === 'absolute') return 'clock';
  const parsed = CompareAlignmentSchema.safeParse(value);
  return parsed.success ? parsed.data : DEFAULT_COMPARE_ALIGNMENT;
}

export function alignmentRequestFields(
  alignment: CompareAlignment,
  occurrence?: EventOccurrence
): Pick<RunComparisonRequest, 'alignment' | 'event_anchor_kind' | 'occurrence'> {
  const option = compareAlignmentOption(alignment);
  if (option.axis === 'clock') return { alignment: 'absolute' };
  if (alignment === 'auto') return { alignment: 'relative' };
  if (alignment === 'elapsed') return { alignment: 'relative', event_anchor_kind: null };
  return { alignment: 'relative', event_anchor_kind: option.eventAnchor, occurrence };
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
