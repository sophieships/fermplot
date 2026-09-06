'use client';

import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type { DesignCatalogUnit } from '@/lib/validation/experiment-design.schema';
import {
  type EventSelection,
  EventSelectionSchema,
  type MethodName,
  MethodNameSchema,
  type SourceKind,
  SourceKindSchema,
} from '@/lib/validation/experiment-responses.schema';
import { designSelectClass } from '../lib/design-utils';
import {
  EVENT_SELECTION_LABELS,
  METHOD_LABELS,
  type MetricChoice,
  SOURCE_LABELS,
  type SpecDraft,
  type WindowKind,
} from '../lib/response-drafts';
import { ResponseBindingsEditor } from './response-bindings-editor';
import { ResponseMetricPicker } from './response-metric-picker';
import { useSelectedResponseMetrics } from '../hooks/use-response-metrics';

const WINDOW_LABELS: Record<WindowKind, string> = {
  all: 'Every observation',
  interval: 'Time interval',
  phase: 'Process phase',
  event: 'Event instant',
};

export function ResponseSpecFields({
  experimentId,
  id,
  draft,
  metrics,
  units,
  disabled,
  onChange,
}: {
  experimentId: string;
  id: string;
  draft: SpecDraft;
  metrics: readonly MetricChoice[];
  units: readonly DesignCatalogUnit[];
  disabled: boolean;
  onChange: (next: SpecDraft) => void;
}) {
  const set = <K extends keyof SpecDraft>(field: K, value: SpecDraft[K]) =>
    onChange({ ...draft, [field]: value });
  const selectedMetric = useSelectedResponseMetrics(draft.metricId ? [draft.metricId] : []);
  const metric =
    selectedMetric.data.find((row) => row.id === draft.metricId) ??
    metrics.find((row) => row.id === draft.metricId);
  const defaultUnitType = metric?.default_unit_id
    ? units.find((unit) => unit.id === metric.default_unit_id)?.unit_type
    : undefined;
  const compatibleUnits = defaultUnitType
    ? units.filter((unit) => unit.unit_type === defaultUnitType)
    : units;
  const isEvent = draft.method === 'event_value:v1';
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <div>
          <Label htmlFor={`${id}-method`}>Calculation</Label>
          <select
            id={`${id}-method`}
            className={designSelectClass}
            value={draft.method}
            disabled={disabled}
            onChange={(event) => {
              const method = MethodNameSchema.parse(event.target.value) as MethodName;
              onChange({
                ...draft,
                method,
                windowKind:
                  method === 'event_value:v1'
                    ? 'event'
                    : draft.windowKind === 'event'
                      ? 'all'
                      : draft.windowKind,
              });
            }}
          >
            {MethodNameSchema.options.map((method) => (
              <option key={method} value={method}>
                {METHOD_LABELS[method]}
              </option>
            ))}
          </select>
          <p className="text-muted-foreground mt-1 font-mono text-xs">{draft.method}</p>
        </div>
        <div>
          <Label htmlFor={`${id}-source`}>Source</Label>
          <select
            id={`${id}-source`}
            className={designSelectClass}
            value={draft.sourceKind}
            disabled={disabled}
            onChange={(event) => {
              const sourceKind = SourceKindSchema.parse(event.target.value) as SourceKind;
              onChange({
                ...draft,
                sourceKind,
                assayMethod: sourceKind === 'assay_results' ? draft.assayMethod : '',
              });
            }}
          >
            {SourceKindSchema.options.map((source) => (
              <option key={source} value={source}>
                {SOURCE_LABELS[source]}
              </option>
            ))}
          </select>
        </div>
        <ResponseMetricPicker
          id={`${id}-metric`}
          value={draft.metricId}
          disabled={disabled}
          onChange={(value) => set('metricId', value)}
        />
        {draft.sourceKind === 'assay_results' && (
          <div>
            <Label htmlFor={`${id}-assay-method`}>Assay method (exact, optional)</Label>
            <Input
              id={`${id}-assay-method`}
              value={draft.assayMethod}
              disabled={disabled}
              onChange={(event) => set('assayMethod', event.target.value)}
            />
            <p className="text-muted-foreground mt-1 text-xs">
              Leave empty to accept results of any method, including results with no method.
            </p>
          </div>
        )}
        <div>
          <Label htmlFor={`${id}-output`}>Output unit</Label>
          <select
            id={`${id}-output`}
            className={designSelectClass}
            value={draft.outputChoice}
            disabled={disabled}
            onChange={(event) => set('outputChoice', event.target.value)}
          >
            <option value="">Choose a unit</option>
            <option value="dimensionless">Dimensionless</option>
            {draft.outputChoice &&
              draft.outputChoice !== 'dimensionless' &&
              !compatibleUnits.some((unit) => unit.id === draft.outputChoice) && (
                <option value={draft.outputChoice}>
                  {units.find((unit) => unit.id === draft.outputChoice)?.symbol ??
                    'Saved unit unavailable'}{' '}
                  · {draft.outputChoice}
                </option>
              )}
            {compatibleUnits.map((unit) => (
              <option key={unit.id} value={unit.id}>
                {unit.symbol} — {unit.name}
              </option>
            ))}
          </select>
          {defaultUnitType && (
            <p className="text-muted-foreground mt-1 text-xs">
              Units of the metric&apos;s dimension ({defaultUnitType}).
            </p>
          )}
        </div>
        <div>
          <Label htmlFor={`${id}-acquisition`}>Acquisition per run</Label>
          <select
            id={`${id}-acquisition`}
            className={designSelectClass}
            value={draft.acquisitionPolicy}
            disabled={disabled}
            onChange={(event) =>
              set('acquisitionPolicy', event.target.value === 'explicit' ? 'explicit' : 'unique')
            }
          >
            <option value="unique">The single eligible acquisition</option>
            <option value="explicit">Bound explicitly per run</option>
          </select>
          <p className="text-muted-foreground mt-1 text-xs">
            A run with several eligible acquisitions is reported as ambiguous, never resolved
            automatically.
          </p>
        </div>
        <label className="flex items-center gap-2 self-end text-sm">
          <input
            type="checkbox"
            checked={draft.includeSuspect}
            disabled={disabled}
            onChange={(event) => set('includeSuspect', event.target.checked)}
          />
          Include suspect observations
        </label>
      </div>
      {draft.acquisitionPolicy === 'explicit' && (
        <ResponseBindingsEditor
          experimentId={experimentId}
          kind="acquisition"
          sourceKind={draft.sourceKind}
          bindings={draft.acquisitionBindings}
          disabled={disabled}
          onChange={(bindings) => set('acquisitionBindings', bindings)}
        />
      )}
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
            {(Object.keys(WINDOW_LABELS) as WindowKind[])
              .filter((kind) => (kind === 'event') === isEvent)
              .map((kind) => (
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
        {draft.windowKind === 'event' && (
          <>
            <div>
              <Label htmlFor={`${id}-event-policy`}>Event per run</Label>
              <select
                id={`${id}-event-policy`}
                className={designSelectClass}
                value={draft.eventPolicy}
                disabled={disabled}
                onChange={(event) =>
                  set('eventPolicy', event.target.value === 'explicit' ? 'explicit' : 'unique_type')
                }
              >
                <option value="unique_type">The single event of a type</option>
                <option value="explicit">Bound explicitly per run</option>
              </select>
            </div>
            {draft.eventPolicy === 'unique_type' && (
              <div>
                <Label htmlFor={`${id}-event-type`}>Event type</Label>
                <Input
                  id={`${id}-event-type`}
                  value={draft.eventType}
                  disabled={disabled}
                  onChange={(event) => set('eventType', event.target.value)}
                />
              </div>
            )}
            <div>
              <Label htmlFor={`${id}-selection`}>Observation to take</Label>
              <select
                id={`${id}-selection`}
                className={designSelectClass}
                value={draft.eventSelection}
                disabled={disabled}
                onChange={(event) =>
                  set(
                    'eventSelection',
                    EventSelectionSchema.parse(event.target.value) as EventSelection
                  )
                }
              >
                {EventSelectionSchema.options.map((selection) => (
                  <option key={selection} value={selection}>
                    {EVENT_SELECTION_LABELS[selection]}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <Label htmlFor={`${id}-tolerance`}>Tolerance (hours, inclusive)</Label>
              <Input
                id={`${id}-tolerance`}
                inputMode="decimal"
                value={draft.eventSelection === 'exact' ? '0' : draft.toleranceHours}
                disabled={disabled || draft.eventSelection === 'exact'}
                onChange={(event) => set('toleranceHours', event.target.value)}
              />
              <p className="text-muted-foreground mt-1 text-xs">
                {draft.eventSelection === 'exact'
                  ? 'Exact matching allows no tolerance.'
                  : 'A positive number of hours; the boundary counts.'}
              </p>
            </div>
          </>
        )}
      </div>
      {draft.windowKind === 'phase' && draft.phasePolicy === 'explicit' && (
        <ResponseBindingsEditor
          experimentId={experimentId}
          kind="phase"
          sourceKind={draft.sourceKind}
          bindings={draft.phaseBindings}
          disabled={disabled}
          onChange={(bindings) => set('phaseBindings', bindings)}
        />
      )}
      {draft.windowKind === 'event' && draft.eventPolicy === 'explicit' && (
        <ResponseBindingsEditor
          experimentId={experimentId}
          kind="event"
          sourceKind={draft.sourceKind}
          bindings={draft.eventBindings}
          disabled={disabled}
          onChange={(bindings) => set('eventBindings', bindings)}
        />
      )}
    </div>
  );
}
