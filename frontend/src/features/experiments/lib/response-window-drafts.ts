import type { ResponseAuthoring } from '@/lib/api/endpoints/analysis-choices';
import type {
  EventSelection,
  EventSelector,
  ScientificSpecV1,
  SourceKind,
} from '@/lib/validation/experiment-responses.schema';

type Window = ScientificSpecV1['selection']['window'];
type EventValueParameters = Extract<
  ScientificSpecV1['calculation'],
  { method: 'event_value:v1' }
>['parameters'];
export type EventToleranceDefaults = ResponseAuthoring['event_tolerance'];

export type BindingDraft = { run_id: string; instance_id: string; event_kind?: string };
export type WindowKind = Window['kind'];

export type EventSelectorDraft = {
  policy: EventSelector['policy'];
  kind: string;
  bindings: BindingDraft[];
};

export type WindowDraft = {
  windowKind: WindowKind;
  startHours: string;
  endHours: string;
  phasePolicy: 'unique_type' | 'explicit';
  phaseType: string;
  phaseBindings: BindingDraft[];
  event: EventSelectorDraft;
  startEvent: EventSelectorDraft;
  endEvent: EventSelectorDraft;
  eventSelection: EventSelection;
  toleranceHours: string;
  toleranceRule: EventValueParameters['tolerance_rule'];
};

export const EVENT_SELECTION_LABELS: Record<EventSelection, string> = {
  exact: 'At the event instant',
  prior: 'Latest before or at the event',
  next: 'Earliest at or after the event',
  nearest: 'Nearest to the event',
};

export function defaultEventTolerance(
  defaults: EventToleranceDefaults,
  source: SourceKind,
  metricCode?: string
): Pick<WindowDraft, 'toleranceHours' | 'toleranceRule'> {
  const { default_hours, metric_hours } = defaults[source];
  const hours =
    metricCode && Object.hasOwn(metric_hours, metricCode) ? metric_hours[metricCode] : undefined;
  return { toleranceHours: String(hours ?? default_hours), toleranceRule: defaults.rule };
}

function eventSelectorDraft(selector?: EventSelector): EventSelectorDraft {
  return {
    policy: selector?.policy ?? 'unique_event_kind:v1',
    kind: selector?.policy === 'unique_event_kind:v1' ? selector.event_kind : '',
    bindings:
      selector?.policy === 'explicit_per_run:v1'
        ? selector.bindings.map((row) => ({
            run_id: row.run_id,
            instance_id: row.event_id,
            event_kind: row.event_kind ?? undefined,
          }))
        : [],
  };
}

function buildEventSelector(
  draft: EventSelectorDraft,
  label: string,
  errors: string[]
): EventSelector {
  if (draft.policy === 'unique_event_kind:v1') {
    if (!draft.kind) errors.push(`Choose a kind for the ${label}.`);
    return { policy: draft.policy, event_kind: draft.kind };
  }
  if (!draft.bindings.length) errors.push(`Bind at least one run to the ${label}.`);
  return {
    policy: 'explicit_per_run:v1',
    bindings: draft.bindings.map((row) => ({
      run_id: row.run_id,
      event_id: row.instance_id,
      ...(row.event_kind ? { event_kind: row.event_kind } : {}),
    })),
  };
}

const numberText = (value: number | undefined) => (value === undefined ? '' : String(value));

export function windowDraft(window?: Window, parameters?: EventValueParameters): WindowDraft {
  const phase = window?.kind === 'phase' ? window.phase : undefined;
  const event = window?.kind === 'event' ? window.event : undefined;
  return {
    windowKind: window?.kind ?? 'all',
    startHours: numberText(window?.kind === 'interval' ? window.start_hours : undefined),
    endHours: numberText(window?.kind === 'interval' ? window.end_hours : undefined),
    phasePolicy: phase?.policy === 'explicit_per_run:v1' ? 'explicit' : 'unique_type',
    phaseType: phase?.policy === 'unique_phase_type:v1' ? phase.phase_type : '',
    phaseBindings:
      phase?.policy === 'explicit_per_run:v1'
        ? phase.bindings.map((row) => ({ run_id: row.run_id, instance_id: row.phase_id }))
        : [],
    event: eventSelectorDraft(event),
    startEvent: eventSelectorDraft(window?.kind === 'event_span' ? window.start : undefined),
    endEvent: eventSelectorDraft(window?.kind === 'event_span' ? window.end : undefined),
    eventSelection: parameters?.selection ?? 'nearest',
    toleranceRule: parameters?.tolerance_rule,
    toleranceHours: numberText(
      parameters && parameters.selection !== 'exact' ? parameters.tolerance_hours : undefined
    ),
  };
}

export function finiteNumber(value: string, message: string, errors: string[]): number | null {
  const number = Number(value.trim());
  if (value.trim() === '' || !Number.isFinite(number)) {
    errors.push(message);
    return null;
  }
  return number;
}

export function hours(value: string, label: string, errors: string[]): number | null {
  return finiteNumber(value, `${label}: enter a finite number of hours.`, errors);
}

export function buildInterval(
  startHours: string,
  endHours: string,
  errors: string[],
  name = 'Window'
) {
  const start = hours(startHours, `${name} start`, errors);
  const end = hours(endHours, `${name} end`, errors);
  if (start === null || end === null) return;
  if (start > end) errors.push(`The ${name.toLowerCase()} start must not exceed its end.`);
  return { kind: 'interval' as const, start_hours: start, end_hours: end };
}

export function buildWindow(draft: WindowDraft, errors: string[]): Window {
  let window: Window = { kind: 'all' };
  if (draft.windowKind === 'interval') {
    window = buildInterval(draft.startHours, draft.endHours, errors) ?? window;
  } else if (draft.windowKind === 'phase') {
    if (draft.phasePolicy === 'unique_type') {
      if (!draft.phaseType.trim()) errors.push('Name the phase type.');
      window = {
        kind: 'phase',
        phase: { policy: 'unique_phase_type:v1', phase_type: draft.phaseType.trim() },
      };
    } else {
      if (!draft.phaseBindings.length) errors.push('Bind at least one run to a phase.');
      window = {
        kind: 'phase',
        phase: {
          policy: 'explicit_per_run:v1',
          bindings: draft.phaseBindings.map((row) => ({
            run_id: row.run_id,
            phase_id: row.instance_id,
          })),
        },
      };
    }
  } else if (draft.windowKind === 'event') {
    window = { kind: 'event', event: buildEventSelector(draft.event, 'event', errors) };
  } else if (draft.windowKind === 'event_span') {
    window = {
      kind: 'event_span',
      start: buildEventSelector(draft.startEvent, 'start event', errors),
      end: buildEventSelector(draft.endEvent, 'end event', errors),
    };
  }
  return window;
}
