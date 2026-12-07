'use client';

import { Label } from '@/components/ui/label';
import { useSelectedMetrics } from '@/hooks/use-metric-search';
import type { DesignCatalogUnit } from '@/lib/api/endpoints/experiment-design';
import { METHOD_LABELS } from '@/lib/response-method-labels';
import { MethodNameSchema, RateFitSchema } from '@/lib/validation/experiment-responses.schema';
import { designSelectClass } from '../lib/design-utils';
import {
  type MetricChoice,
  rateChoiceMatches,
  rateFitLabel,
  type SpecDraft,
} from '../lib/response-spec-drafts';
import { eventToleranceHours } from '../lib/response-window-drafts';
import { ResponseBindingsEditor } from './response-bindings-editor';
import { ResponseMethodSelect } from './response-method-select';
import { ResponseMetricFields } from './response-metric-fields';
import { ResponseWindowFields } from './response-window-fields';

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
  const massUnit = units.find((unit) => unit.symbol === 'g/L');
  const defaultUnitType =
    draft.titerBasis && draft.titerBasis !== 'active_titer'
      ? massUnit?.unit_type
      : units.find((unit) => unit.id === metric?.default_unit_id)?.unit_type;
  const compatibleUnits = defaultUnitType
    ? units.filter((unit) => unit.unit_type === defaultUnitType)
    : units;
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
  const setMethod = (value: string) => {
    const method = MethodNameSchema.parse(value);
    onChange({
      ...draft,
      method,
      ...(method === 'event_value:v1' && !draft.toleranceHours
        ? {
            defaultTolerance: true,
            toleranceHours: eventToleranceHours(draft.sourceKind, metric?.code),
          }
        : {}),
      titerBasis: method === 'rate:v1' ? '' : draft.titerBasis,
      rateFit:
        method === 'rate:v1' ? (rateChoices[0]?.approval.fit ?? draft.rateFit) : draft.rateFit,
      inputBasisChoice: '',
      outputChoice: method === 'rate:v1' || draft.method === 'rate:v1' ? '' : draft.outputChoice,
      windowKind:
        method === 'event_value:v1'
          ? 'event'
          : draft.windowKind === 'event'
            ? 'all'
            : draft.windowKind,
    });
  };
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <ResponseMethodSelect
          id={id}
          value={draft.method}
          options={MethodNameSchema.options
            .filter((method) => method !== 'rate:v1' || rateChoices.length > 0 || isRate)
            .map((method) => ({ value: method, label: METHOD_LABELS[method] }))}
          disabled={disabled}
          onChange={setMethod}
        />
        <ResponseMetricFields
          id={id}
          draft={draft}
          metric={metric}
          selectedMetric={selectedMetric}
          massUnitId={massUnit?.id}
          disabled={disabled}
          onChange={onChange}
        />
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
      <ResponseWindowFields
        experimentId={experimentId}
        id={id}
        draft={draft}
        allowed={
          draft.method === 'event_value:v1' ? ['event'] : ['all', 'interval', 'phase', 'event_span']
        }
        sourceKind={draft.sourceKind}
        metricCode={metric?.code}
        disabled={disabled}
        onChange={(patch) => onChange({ ...draft, ...patch })}
      />
    </div>
  );
}
