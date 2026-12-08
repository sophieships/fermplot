import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  EventSelectionSchema,
  type SourceKind,
} from '@/lib/validation/experiment-responses.schema';
import { designSelectClass } from '../lib/design-utils';
import {
  defaultEventTolerance,
  EVENT_SELECTION_LABELS,
  type EventToleranceDefaults,
  type WindowDraft,
  type WindowKind,
} from '../lib/response-window-drafts';
import { ResponseBindingsEditor } from './response-bindings-editor';
import { ResponseEventSelectorFields } from './response-event-selector-fields';

const WINDOW_LABELS: Record<WindowKind, string> = {
  all: 'Every observation',
  interval: 'Time interval',
  phase: 'Process phase',
  event_span: 'Between events',
  event: 'Event instant',
};

export function ResponseWindowFields({
  experimentId,
  id,
  draft,
  allowed,
  sourceKind,
  metricCode,
  toleranceDefaults,
  disabled,
  onChange,
}: {
  experimentId: string;
  id: string;
  draft: WindowDraft;
  allowed: readonly WindowKind[];
  sourceKind: SourceKind;
  metricCode?: string;
  toleranceDefaults?: EventToleranceDefaults;
  disabled: boolean;
  onChange: (patch: Partial<WindowDraft>) => void;
}) {
  const set = <K extends keyof WindowDraft>(field: K, value: WindowDraft[K]) =>
    onChange({ [field]: value });
  return (
    <>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <div>
          <Label htmlFor={`${id}-window`}>Window</Label>
          <select
            id={`${id}-window`}
            className={designSelectClass}
            value={draft.windowKind}
            disabled={disabled}
            onChange={(event) => set('windowKind', event.target.value as WindowKind)}
          >
            {allowed.map((kind) => (
              <option key={kind} value={kind}>
                {WINDOW_LABELS[kind]}
              </option>
            ))}
          </select>
        </div>
        {draft.windowKind === 'interval' && (
          <>
            <div>
              <Label htmlFor={`${id}-start`}>Start (hours, source-relative)</Label>
              <Input
                id={`${id}-start`}
                inputMode="decimal"
                value={draft.startHours}
                disabled={disabled}
                onChange={(event) => set('startHours', event.target.value)}
              />
            </div>
            <div>
              <Label htmlFor={`${id}-end`}>End (hours, source-relative)</Label>
              <Input
                id={`${id}-end`}
                inputMode="decimal"
                value={draft.endHours}
                disabled={disabled}
                onChange={(event) => set('endHours', event.target.value)}
              />
            </div>
          </>
        )}
        {draft.windowKind === 'phase' && (
          <>
            <div>
              <Label htmlFor={`${id}-phase-policy`}>Phase per run</Label>
              <select
                id={`${id}-phase-policy`}
                className={designSelectClass}
                value={draft.phasePolicy}
                disabled={disabled}
                onChange={(event) =>
                  set('phasePolicy', event.target.value === 'explicit' ? 'explicit' : 'unique_type')
                }
              >
                <option value="unique_type">The single phase of a type</option>
                <option value="explicit">Bound explicitly per run</option>
              </select>
            </div>
            {draft.phasePolicy === 'unique_type' && (
              <div>
                <Label htmlFor={`${id}-phase-type`}>Phase type</Label>
                <Input
                  id={`${id}-phase-type`}
                  value={draft.phaseType}
                  disabled={disabled}
                  onChange={(event) => set('phaseType', event.target.value)}
                />
              </div>
            )}
          </>
        )}
        {draft.windowKind === 'event_span' &&
          (['startEvent', 'endEvent'] as const).map((edge) => (
            <ResponseEventSelectorFields
              key={edge}
              id={`${id}-${edge}`}
              label={edge === 'startEvent' ? 'Start event' : 'End event'}
              experimentId={experimentId}
              sourceKind={sourceKind}
              draft={draft[edge]}
              disabled={disabled}
              onChange={(selector) => set(edge, selector)}
            />
          ))}
        {draft.windowKind === 'event' && (
          <>
            <ResponseEventSelectorFields
              id={`${id}-event`}
              label="Event"
              experimentId={experimentId}
              sourceKind={sourceKind}
              draft={draft.event}
              disabled={disabled}
              onChange={(selector) => set('event', selector)}
            />
            <div>
              <Label htmlFor={`${id}-selection`}>Observation to take</Label>
              <select
                id={`${id}-selection`}
                className={designSelectClass}
                value={draft.eventSelection}
                disabled={disabled}
                onChange={(event) => {
                  const eventSelection = EventSelectionSchema.parse(event.target.value);
                  onChange({
                    eventSelection,
                    ...(eventSelection !== 'exact' &&
                      !draft.toleranceHours &&
                      toleranceDefaults &&
                      defaultEventTolerance(toleranceDefaults, sourceKind, metricCode)),
                  });
                }}
              >
                {EventSelectionSchema.options.map((selection) => (
                  <option key={selection} value={selection}>
                    {EVENT_SELECTION_LABELS[selection]}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <Label htmlFor={`${id}-tolerance`}>
                Tolerance (hours, inclusive)
                {draft.toleranceRule && draft.eventSelection !== 'exact' && ' · Default'}
              </Label>
              <Input
                id={`${id}-tolerance`}
                inputMode="decimal"
                value={draft.eventSelection === 'exact' ? '0' : draft.toleranceHours}
                disabled={disabled || draft.eventSelection === 'exact'}
                onChange={(event) =>
                  onChange({
                    toleranceHours: event.target.value,
                    toleranceRule: undefined,
                  })
                }
              />
              {draft.eventSelection === 'exact' && (
                <p className="text-muted-foreground mt-1 text-xs">
                  Exact matching allows no tolerance.
                </p>
              )}
            </div>
          </>
        )}
      </div>
      {draft.windowKind === 'phase' && draft.phasePolicy === 'explicit' && (
        <ResponseBindingsEditor
          experimentId={experimentId}
          kind="phase"
          sourceKind={sourceKind}
          bindings={draft.phaseBindings}
          disabled={disabled}
          onChange={(bindings) => set('phaseBindings', bindings)}
        />
      )}
    </>
  );
}
