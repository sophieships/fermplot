import { FormulaFields } from '@/components/formula-fields';
import { Label } from '@/components/ui/label';
import { useSelectedMetrics } from '@/hooks/use-metric-search';
import type { BalanceMethodOption } from '@/lib/api/endpoints/balance-methods';
import type { DesignCatalogUnit } from '@/lib/api/endpoints/experiment-design';
import { formulaDraft, type Operand } from '@/lib/quantity-formula';
import { MethodNameSchema, RateFitSchema } from '@/lib/validation/experiment-responses.schema';
import { designSelectClass } from '../lib/design-utils';
import type { ResponseDraft } from '../lib/response-drafts';
import {
  changeScalarMethod,
  type MetricChoice,
  rateChoiceMatches,
  rateFitLabel,
  type SpecDraft,
} from '../lib/response-spec-drafts';
import type { EventToleranceDefaults } from '../lib/response-window-drafts';
import { ResponseBindingsEditor } from './response-bindings-editor';
import { ResponseMethodSelect } from './response-method-select';
import { ResponseMetricFields } from './response-metric-fields';
import { ResponseWindowFields } from './response-window-fields';

export function ResponseSpecFields({
  experimentId,
  id,
  draft,
  operands = [],
  changes = [],
  metrics,
  units,
  toleranceDefaults,
  quantity,
  fixedBasis = false,
  disabled,
  onChange,
  balances,
}: {
  experimentId: string;
  id: string;
  draft: SpecDraft;
  operands?: Operand[];
  changes?: Operand[];
  metrics: readonly MetricChoice[];
  units: readonly DesignCatalogUnit[];
  toleranceDefaults?: EventToleranceDefaults;
  quantity?: ResponseDraft['quantity'];
  fixedBasis?: boolean;
  disabled: boolean;
  onChange: (next: SpecDraft) => void;
  balances?: {
    methods: readonly BalanceMethodOption[];
    onSelect: (option: BalanceMethodOption) => void;
  };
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
    const balance = balances?.methods.find(({ method }) => method === value);
    if (balance) balances?.onSelect(balance);
    else
      onChange(changeScalarMethod(draft, MethodNameSchema.parse(value), metric, toleranceDefaults));
  };
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <ResponseMethodSelect
          id={id}
          value={draft.method}
          rateAvailable={rateChoices.length > 0}
          balanceMethods={balances?.methods}
          disabled={disabled || Boolean(quantity)}
          onChange={setMethod}
        />
        <ResponseMetricFields
          id={id}
          draft={draft}
          metric={metric}
          selectedMetric={selectedMetric}
          massUnitId={massUnit?.id}
          toleranceDefaults={toleranceDefaults}
          quantity={quantity}
          fixedBasis={fixedBasis}
          disabled={disabled || (Boolean(quantity) && !toleranceDefaults)}
          onChange={(next) => onChange({ ...next, formula: formulaDraft() })}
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
          <Label htmlFor={`${id}-output`}>
            {draft.formula?.operation ? 'Reading unit' : 'Output unit'}
          </Label>
          <select
            id={`${id}-output`}
            className={designSelectClass}
            value={draft.outputChoice}
            disabled={disabled || (isRate && !outputUnits.length)}
            onChange={(event) =>
              onChange({ ...draft, outputChoice: event.target.value, formula: formulaDraft() })
            }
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
      {!quantity &&
        !isRate &&
        draft.method !== 'event_value:v1' &&
        (!draft.titerBasis || draft.titerBasis === 'concentration') && (
          <FormulaFields
            draft={draft.formula ?? formulaDraft()}
            source={draft.sourceKind}
            suspect={draft.includeSuspect}
            changes={changes}
            choices={operands}
            basis={draft.outputChoice}
            name={metric?.display_name ?? 'First summary'}
            interval={draft.windowKind === 'interval'}
            units={Object.fromEntries(units.map((u) => [u.symbol, u.id]))}
            onChange={(formula) => set('formula', formula)}
          />
        )}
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
        toleranceDefaults={toleranceDefaults}
        disabled={disabled || Boolean(quantity)}
        onChange={(patch) => onChange({ ...draft, ...patch })}
      />
    </div>
  );
}
