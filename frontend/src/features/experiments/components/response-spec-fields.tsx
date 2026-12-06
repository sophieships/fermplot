'use client';

import { LoadError } from '@/components/load-error';
import { MetricPicker } from '@/components/metric-picker';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useRunFactCatalog } from '@/features/runs';
import { useSelectedMetrics } from '@/hooks/use-metric-search';
import type { DesignCatalogUnit } from '@/lib/api/endpoints/experiment-design';
import { METHOD_LABELS } from '@/lib/response-method-labels';
import {
  type EventSelection,
  EventSelectionSchema,
  type MethodName,
  MethodNameSchema,
  RateFitSchema,
  type SourceKind,
  SourceKindSchema,
} from '@/lib/validation/experiment-responses.schema';
import { designSelectClass } from '../lib/design-utils';
import {
  EVENT_SELECTION_LABELS,
  type MetricChoice,
  rateChoiceMatches,
  rateFitLabel,
  SOURCE_LABELS,
  type SpecDraft,
  type WindowKind,
} from '../lib/response-spec-drafts';
import { ResponseBindingsEditor } from './response-bindings-editor';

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
  const selectedMetric = useSelectedMetrics(draft.metricId ? [draft.metricId] : []);
  const chosenMetric = selectedMetric.data.find((row) => row.id === draft.metricId);
  const metric = chosenMetric ?? metrics.find((row) => row.id === draft.metricId);
  const defaultUnitType = metric?.default_unit_id
    ? units.find((unit) => unit.id === metric.default_unit_id)?.unit_type
    : undefined;
  const compatibleUnits = defaultUnitType
    ? units.filter((unit) => unit.unit_type === defaultUnitType)
    : units;
  const metricLabel = !draft.metricId
    ? undefined
    : chosenMetric
      ? `${chosenMetric.display_name} (${chosenMetric.code})${chosenMetric.is_active ? '' : ' · Inactive'}`
      : `${selectedMetric.loading ? 'Loading selected metric' : 'Selected metric unavailable'} · ${draft.metricId}`;
  const rateChoices = chosenMetric?.rate_choices ?? [];
  const isRate = draft.method === 'rate:v1';
  const approvedRate = rateChoices.some((choice) => rateChoiceMatches(draft, choice));
  const basisKey = (choice: (typeof rateChoices)[number]) =>
    choice.approval.input_basis.dimensionless
      ? 'dimensionless'
      : choice.approval.input_basis.unit_id!;
  const basisChoices = [
    ...new Set(rateChoices.filter((choice) => choice.approval.fit === draft.rateFit).map(basisKey)),
  ];
  const outputIds = new Set(
    rateChoices
      .filter(
        (choice) =>
          choice.approval.fit === draft.rateFit && basisKey(choice) === draft.inputBasisChoice
      )
      .map((choice) => choice.approval.output_unit_id)
  );
  const outputUnits = isRate ? units.filter((unit) => outputIds.has(unit.id)) : compatibleUnits;
  const unitLabel = (unitId: string) =>
    unitId === 'dimensionless'
      ? 'Dimensionless'
      : (units.find((unit) => unit.id === unitId)?.symbol ?? `Unit ${unitId}`);
  const isEvent = draft.method === 'event_value:v1';
  const choosingEventKind = draft.windowKind === 'event' && draft.eventPolicy === 'unique_kind';
  const eventKinds = useRunFactCatalog('eventKinds', choosingEventKind);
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
                rateFit:
                  method === 'rate:v1'
                    ? (rateChoices[0]?.approval.fit ?? draft.rateFit)
                    : draft.rateFit,
                inputBasisChoice: '',
                outputChoice:
                  method === 'rate:v1' || draft.method === 'rate:v1' ? '' : draft.outputChoice,
                windowKind:
                  method === 'event_value:v1'
                    ? 'event'
                    : draft.windowKind === 'event'
                      ? 'all'
                      : draft.windowKind,
              });
            }}
          >
            {MethodNameSchema.options
              .filter((method) => method !== 'rate:v1' || rateChoices.length > 0 || isRate)
              .map((method) => (
                <option key={method} value={method}>
                  {METHOD_LABELS[method]}
                </option>
              ))}
          </select>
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
        <div className="space-y-2">
          <Label htmlFor={`${id}-metric`}>Metric</Label>
          <MetricPicker
            id={`${id}-metric`}
            label={metricLabel}
            placeholder="Choose a metric"
            disabled={disabled}
            selectedIds={draft.metricId ? [draft.metricId] : []}
            onSelect={(row) =>
              onChange({
                ...draft,
                metricId: row.id,
                ...(isRate ? { inputBasisChoice: '', outputChoice: '' } : {}),
              })
            }
          />
          {selectedMetric.error && (
            <LoadError error={selectedMetric.error} onRetry={() => void selectedMetric.refetch()} />
          )}
        </div>
        {draft.sourceKind === 'assay_results' && (
          <div>
            <Label htmlFor={`${id}-assay-method`}>Assay method (exact, optional)</Label>
            <Input
              id={`${id}-assay-method`}
              value={draft.assayMethod}
              disabled={disabled}
              onChange={(event) => set('assayMethod', event.target.value)}
            />
            <p className="text-muted-foreground mt-1 text-xs">Leave empty to accept any method.</p>
          </div>
        )}
        {isRate && (
          <>
            <div>
              <Label htmlFor={`${id}-rate-fit`}>Rate fit</Label>
              <select
                id={`${id}-rate-fit`}
                className={designSelectClass}
                value={draft.rateFit}
                disabled={disabled || !rateChoices.length}
                onChange={(event) =>
                  onChange({
                    ...draft,
                    rateFit: RateFitSchema.parse(event.target.value),
                    inputBasisChoice: '',
                    outputChoice: '',
                  })
                }
              >
                {!RateFitSchema.safeParse(draft.rateFit).success && (
                  <option value={draft.rateFit} disabled>
                    {rateFitLabel(draft.rateFit)}
                  </option>
                )}
                {RateFitSchema.options
                  .filter(
                    (fit) =>
                      fit === draft.rateFit ||
                      rateChoices.some((choice) => choice.approval.fit === fit)
                  )
                  .map((fit) => (
                    <option key={fit} value={fit}>
                      {rateFitLabel(fit)}
                    </option>
                  ))}
              </select>
            </div>
            <div>
              <Label htmlFor={`${id}-rate-basis`}>Input basis</Label>
              <select
                id={`${id}-rate-basis`}
                className={designSelectClass}
                value={draft.inputBasisChoice}
                disabled={disabled || !basisChoices.length}
                onChange={(event) =>
                  onChange({ ...draft, inputBasisChoice: event.target.value, outputChoice: '' })
                }
              >
                <option value="">Choose a reviewed basis</option>
                {draft.inputBasisChoice && !basisChoices.includes(draft.inputBasisChoice) && (
                  <option value={draft.inputBasisChoice}>
                    {unitLabel(draft.inputBasisChoice)} — approval unavailable
                  </option>
                )}
                {basisChoices.map((basis) => (
                  <option key={basis} value={basis}>
                    {unitLabel(basis)}
                  </option>
                ))}
              </select>
            </div>
            {!approvedRate && (
              <p
                role="status"
                className="text-muted-foreground text-sm sm:col-span-2 lg:col-span-3"
              >
                {selectedMetric.loading
                  ? 'Loading reviewed rate choices…'
                  : rateChoices.length
                    ? 'Choose a reviewed fit, input basis and output unit.'
                    : 'No current reviewed rate choices are available. Reload the catalog before editing a rate.'}
              </p>
            )}
          </>
        )}
        <div>
          <Label htmlFor={`${id}-output`}>Output unit</Label>
          <select
            id={`${id}-output`}
            className={designSelectClass}
            value={draft.outputChoice}
            disabled={disabled || (isRate && !outputUnits.length)}
            onChange={(event) => set('outputChoice', event.target.value)}
          >
            <option value="">Choose a unit</option>
            {draft.outputChoice && !outputUnits.some((unit) => unit.id === draft.outputChoice) && (
              <option value={draft.outputChoice}>
                {units.find((unit) => unit.id === draft.outputChoice)?.symbol ??
                  'Saved unit unavailable'}{' '}
                · {draft.outputChoice}
              </option>
            )}
            {outputUnits.map((unit) => (
              <option key={unit.id} value={unit.id}>
                {unit.symbol} — {unit.name}
              </option>
            ))}
          </select>
          {!isRate && defaultUnitType && (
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
                  set('eventPolicy', event.target.value === 'explicit' ? 'explicit' : 'unique_kind')
                }
              >
                {draft.eventPolicy === 'legacy_type' && (
                  <option value="legacy_type" disabled>
                    Source label: {draft.legacyEventType}
                  </option>
                )}
                <option value="unique_kind">The single event of a kind</option>
                <option value="explicit">Bound explicitly per run</option>
              </select>
            </div>
            {choosingEventKind && (
              <div>
                <Label htmlFor={`${id}-event-kind`}>Event kind</Label>
                <select
                  id={`${id}-event-kind`}
                  className={designSelectClass}
                  value={draft.eventKind}
                  disabled={disabled || !eventKinds.data}
                  onChange={(event) => set('eventKind', event.target.value)}
                >
                  <option value="">{eventKinds.isPending ? 'Loading…' : 'Choose a kind'}</option>
                  {draft.eventKind &&
                    !eventKinds.data?.some((row) => row.code === draft.eventKind) && (
                      <option value={draft.eventKind}>{draft.eventKind}</option>
                    )}
                  {eventKinds.data?.map((row) => (
                    <option key={row.code} value={row.code}>
                      {row.label}
                      {row.retired_at ? ' (retired)' : ''}
                    </option>
                  ))}
                </select>
                {eventKinds.isError && (
                  <LoadError error={eventKinds.error} onRetry={() => void eventKinds.refetch()} />
                )}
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
