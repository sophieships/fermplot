import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type { ResponseAuthoring } from '@/lib/api/endpoints/analysis-choices';
import type { BalanceMethodOption } from '@/lib/api/endpoints/balance-methods';
import type { DesignCatalogUnit } from '@/lib/api/endpoints/experiment-design';
import { operand } from '@/lib/quantity-formula';
import {
  AnalysisScaleSchema,
  MethodNameSchema,
  ResponseObjectiveSchema,
} from '@/lib/validation/experiment-responses.schema';
import { useResponsePreview } from '../hooks/use-response-preview';
import type { RoleDiagnostic } from '../hooks/use-study-command';
import { balanceDraft, changeBalanceMethod } from '../lib/balance-drafts';
import type { ClosureCatalog } from '../lib/closure-drafts';
import { designSelectClass } from '../lib/design-utils';
import { SCALE_LABELS } from '../lib/effects-display';
import {
  changedSpec,
  moveDraft,
  OBJECTIVE_LABELS,
  type ResponseDraft,
} from '../lib/response-drafts';
import { buildSpec, changeScalarMethod, type MetricChoice } from '../lib/response-spec-drafts';
import { BalanceSpecFields } from './balance-spec-fields';
import { ResponseMethodSelect } from './response-method-select';
import { ResponsePreviewControl } from './response-preview';
import { ResponseSpecFields } from './response-spec-fields';

export function ResponseEditor({
  experimentId,
  plannedUnitCount,
  drafts,
  metrics,
  units,
  authoring,
  disabled,
  onChange,
  onDenied,
  onReload,
  balanceMethods = [],
  closureCatalog,
  cohortHasGasSources = false,
  roleDiagnostics = [],
}: {
  experimentId: string;
  plannedUnitCount?: number;
  drafts: ResponseDraft[];
  metrics: readonly MetricChoice[];
  units: readonly DesignCatalogUnit[];
  authoring?: ResponseAuthoring;
  disabled: boolean;
  onChange: (drafts: ResponseDraft[]) => void;
  onDenied: () => void;
  onReload: () => void;
  balanceMethods?: readonly BalanceMethodOption[];
  closureCatalog?: ClosureCatalog;
  cohortHasGasSources?: boolean;
  roleDiagnostics?: readonly RoleDiagnostic[];
}) {
  const toleranceDefaults = authoring?.event_tolerance;
  const update = (key: string, patch: Partial<ResponseDraft>) =>
    onChange(drafts.map((row) => (row.key === key ? { ...row, ...patch } : row)));
  const affectedResponses = drafts.flatMap((draft) =>
    plannedUnitCount !== 0 &&
    draft.original &&
    (draft.retire || changedSpec(draft, metrics, balanceMethods, closureCatalog, []))
      ? [draft.original.label]
      : []
  );
  // One preview for the whole editor: a second draft cannot take a preparation slot while
  // another draft's preview is still in flight. `disabled` carries the caller's
  // `responses.write` check, so a preview needs the same authority as authoring.
  const preview = useResponsePreview({ experimentId, onDenied });
  return (
    <div className="space-y-4">
      {drafts.map((draft, index) => {
        const id = `response-${draft.key}`;
        const name = draft.original?.label || `New response ${index + 1}`;
        const balance = draft.balance;
        const balanceOption = balanceMethods.find(({ method }) => method === balance?.method);
        const chooseBalance = (option: BalanceMethodOption) =>
          update(draft.key, {
            balance: changeBalanceMethod(
              balance ?? balanceDraft(),
              option,
              cohortHasGasSources && !draft.original
            ),
          });
        const previewProps = {
          experimentId,
          id,
          draftKey: draft.key,
          disabled:
            disabled || (preview.request.busy && preview.request.requested?.owner !== draft.key),
          preview,
          onReload,
        };
        return (
          <fieldset key={draft.key} className="rounded-md border bg-card p-4" disabled={disabled}>
            <legend className="px-1 text-sm font-medium">
              {name}
              {draft.retire ? ' — will retire' : ''}
              {draft.original && (
                <span className="text-muted-foreground ml-2 font-normal">
                  spec version {draft.original.active_spec.version}
                </span>
              )}
            </legend>
            <div className="mb-3 flex flex-wrap items-center gap-2">
              <span className="text-muted-foreground text-xs">
                Order <span className="font-mono tabular-nums">{draft.position}</span>
              </span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={disabled || index === 0}
                aria-label={`Move ${name} up`}
                onClick={() => onChange(moveDraft(drafts, draft.key, -1))}
              >
                Move up
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={disabled || index === drafts.length - 1}
                aria-label={`Move ${name} down`}
                onClick={() => onChange(moveDraft(drafts, draft.key, 1))}
              >
                Move down
              </Button>
              <span className="flex-1" />
              {draft.original && (
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={draft.retire}
                    onChange={(event) => update(draft.key, { retire: event.target.checked })}
                  />
                  Retire this response
                </label>
              )}
            </div>
            {draft.original && (
              <details className="mb-3 text-xs text-muted-foreground">
                <summary className="cursor-pointer">Response identity</summary>
                <dl className="mt-2 space-y-1 break-all">
                  <dt>Response ID</dt>
                  <dd className="font-mono">{draft.original.id}</dd>
                  <dt>Active spec ID</dt>
                  <dd className="font-mono">{draft.original.active_spec.id}</dd>
                </dl>
              </details>
            )}
            {!draft.retire && (
              <div className="space-y-4">
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                  <div>
                    <Label htmlFor={`${id}-label`}>Label</Label>
                    <Input
                      id={`${id}-label`}
                      value={draft.label}
                      maxLength={120}
                      onChange={(event) => update(draft.key, { label: event.target.value })}
                    />
                  </div>
                  <div>
                    <Label htmlFor={`${id}-objective`}>Objective</Label>
                    <select
                      id={`${id}-objective`}
                      className={designSelectClass}
                      value={draft.objective}
                      onChange={(event) => {
                        const objective = ResponseObjectiveSchema.parse(event.target.value);
                        update(draft.key, {
                          objective,
                          targetValue: objective === 'target' ? draft.targetValue : '',
                          rangeLow: objective === 'within_range' ? draft.rangeLow : '',
                          rangeHigh: objective === 'within_range' ? draft.rangeHigh : '',
                        });
                      }}
                    >
                      {ResponseObjectiveSchema.options.map((objective) => (
                        <option key={objective} value={objective}>
                          {OBJECTIVE_LABELS[objective]}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <Label htmlFor={`${id}-scale`}>Analysis scale</Label>
                    <select
                      id={`${id}-scale`}
                      aria-describedby={`${id}-variance`}
                      className={designSelectClass}
                      value={draft.analysisScale}
                      disabled={Boolean(draft.original)}
                      onChange={(event) =>
                        update(draft.key, {
                          analysisScale: AnalysisScaleSchema.parse(event.target.value),
                        })
                      }
                    >
                      {AnalysisScaleSchema.options.map((scale) => (
                        <option key={scale} value={scale}>
                          {SCALE_LABELS[scale]}
                        </option>
                      ))}
                    </select>
                    <small id={`${id}-variance`} className="text-muted-foreground">
                      Effects assumes equal variance on this scale. If spread grows with the mean,
                      bounds can be too narrow.
                    </small>
                  </div>
                  <label className="flex items-center gap-2 self-end text-sm">
                    <input
                      type="radio"
                      name="response-primary"
                      checked={draft.isPrimary}
                      onChange={() =>
                        onChange(
                          drafts.map((row) => ({ ...row, isPrimary: row.key === draft.key }))
                        )
                      }
                    />
                    Primary response
                  </label>
                  {draft.objective === 'target' && (
                    <div>
                      <Label htmlFor={`${id}-target`}>Target value</Label>
                      <Input
                        id={`${id}-target`}
                        inputMode="decimal"
                        value={draft.targetValue}
                        onChange={(event) => update(draft.key, { targetValue: event.target.value })}
                      />
                    </div>
                  )}
                  {draft.objective === 'within_range' && (
                    <>
                      <div>
                        <Label htmlFor={`${id}-low`}>Range low</Label>
                        <Input
                          id={`${id}-low`}
                          inputMode="decimal"
                          value={draft.rangeLow}
                          onChange={(event) => update(draft.key, { rangeLow: event.target.value })}
                        />
                      </div>
                      <div>
                        <Label htmlFor={`${id}-high`}>Range high</Label>
                        <Input
                          id={`${id}-high`}
                          inputMode="decimal"
                          value={draft.rangeHigh}
                          onChange={(event) => update(draft.key, { rangeHigh: event.target.value })}
                        />
                      </div>
                    </>
                  )}
                </div>
                {balance ? (
                  balanceOption && (
                    <ResponsePreviewControl
                      {...previewProps}
                      balance={{
                        draft: balance,
                        option: balanceOption,
                        closureCatalog,
                        renderFields: (previewOutcome) => (
                          <BalanceSpecFields
                            experimentId={experimentId}
                            id={id}
                            draft={balance}
                            option={balanceOption}
                            closureCatalog={closureCatalog}
                            disabled={disabled}
                            previewOutcome={previewOutcome}
                            roleErrors={roleDiagnostics.filter(
                              (error) => error.label === draft.label.trim()
                            )}
                            onChange={(balance) => update(draft.key, { balance })}
                            methodField={
                              <ResponseMethodSelect
                                id={id}
                                value={balanceOption.method}
                                rateAvailable={metrics.some(
                                  ({ id, rate_choices }) =>
                                    id === draft.spec.metricId && Boolean(rate_choices?.length)
                                )}
                                balanceMethods={balanceMethods}
                                disabled={disabled}
                                onChange={(value) => {
                                  const option = balanceMethods.find(
                                    ({ method }) => method === value
                                  );
                                  if (option) chooseBalance(option);
                                  else
                                    update(draft.key, {
                                      balance: null,
                                      spec: changeScalarMethod(
                                        draft.spec,
                                        MethodNameSchema.parse(value),
                                        metrics.find(({ id }) => id === draft.spec.metricId),
                                        toleranceDefaults
                                      ),
                                    });
                                }}
                              />
                            }
                          />
                        ),
                      }}
                    />
                  )
                ) : (
                  <>
                    <ResponseSpecFields
                      experimentId={experimentId}
                      id={id}
                      draft={draft.spec}
                      changes={drafts.flatMap((other) => {
                        if (other === draft || other.balance || other.retire) return [];
                        const built = buildSpec(other.spec);
                        return built.ok ? operand(other.label, built.spec, true) : [];
                      })}
                      operands={drafts.flatMap((other) => {
                        if (other === draft || other.balance || other.retire) return [];
                        const built = buildSpec(other.spec);
                        return built.ok ? operand(other.label, built.spec) : [];
                      })}
                      metrics={metrics}
                      units={units}
                      toleranceDefaults={toleranceDefaults}
                      quantity={draft.quantity}
                      fixedBasis={Boolean(draft.original?.quantity)}
                      disabled={disabled}
                      onChange={(spec) => update(draft.key, { spec })}
                      balances={{ methods: balanceMethods, onSelect: chooseBalance }}
                    />
                    <ResponsePreviewControl {...previewProps} spec={draft.spec} />
                  </>
                )}
              </div>
            )}
          </fieldset>
        );
      })}
      {affectedResponses.length > 0 && (
        <p role="alert" className="text-sm text-warning wrap-anywhere">
          Saving permanently closes any prediction checks awaiting a run for{' '}
          {affectedResponses.join(', ')}. Existing run assignments remain, but their comparisons
          become unavailable.
        </p>
      )}
    </div>
  );
}
