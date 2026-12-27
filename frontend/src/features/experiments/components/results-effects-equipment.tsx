import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type {
  EffectsEquipmentRead,
  EffectsEquipmentRequest,
  EffectsFit,
  EquipmentPoint,
  ResponseEffects,
  StudyEffectsRead,
} from '@/lib/api/endpoints/study-results';
import { compareDecimal } from '@/lib/compare-decimal';
import { formatMeasurement } from '@/lib/format-measurement';
import {
  fittedRunsPerUnit,
  POINTWISE_COVERAGE,
  predictionScale,
  predictionTarget,
  settingFactors,
  unitSizeText,
} from '../lib/effects-display';

export function equipmentRequest(
  data: FormData,
  effects: StudyEffectsRead,
  responseId: string,
  digest: string,
  grid: boolean
): EffectsEquipmentRequest {
  const common = {
    response_id: responseId,
    inputs_digest: digest,
    execution_block: data.get('block')?.toString() || null,
  };
  const ids = Object.values(effects.factor_ids);
  const value = (name: string) => String(data.get(name));
  if (grid) {
    return {
      ...common,
      axes: Object.fromEntries(
        ids.map((id) => [
          id,
          {
            low: value(`${id}-low`),
            high: value(`${id}-high`),
            step: value(`${id}-step`),
            half_width: value(`${id}-width`),
          },
        ])
      ),
    };
  }
  return {
    ...common,
    setting: Object.fromEntries(
      ids.map((id) => [id, { value: value(id), half_width: value(`${id}-width`) }])
    ),
  };
}

export function NumericFields({
  inputId,
  field,
  factor,
  coding,
  grid,
  checking,
  levels,
}: {
  inputId: string;
  field: string;
  factor: string;
  coding: Extract<EffectsFit['factor_coding'][string], { kind: 'numeric' }>;
  grid: boolean;
  checking: boolean;
  levels: string[];
}) {
  const label = coding.unit ? `${factor} (${coding.unit})` : factor;
  const range = grid ? levels.sort(compareDecimal) : [];
  function fieldInput(key: string, title: string, initial?: string, min?: number) {
    return (
      <div className="min-w-0 space-y-1">
        <Label htmlFor={`${inputId}-${key}`}>{title}</Label>
        <Input
          id={`${inputId}-${key}`}
          aria-label={`${factor} ${title.toLowerCase()}`}
          name={`${field}-${key}`}
          type="number"
          step="any"
          min={min}
          required
          defaultValue={initial}
        />
      </div>
    );
  }
  return (
    <>
      {grid && <span className="font-medium">{label}</span>}
      <div
        className={
          grid
            ? 'grid grid-cols-2 gap-2 sm:grid-cols-4'
            : checking
              ? 'grid grid-cols-2 gap-2 items-end'
              : undefined
        }
      >
        <div className="min-w-0 space-y-1" hidden={grid}>
          <Label htmlFor={inputId}>{label}</Label>
          <Input
            id={inputId}
            name={field}
            type="number"
            step="any"
            disabled={grid}
            defaultValue={coding.center}
            required
          />
        </div>
        {grid && (
          <>
            {fieldInput('low', 'Low', range[0])}
            {fieldInput('high', 'High', range.at(-1))}
            {fieldInput('step', 'Increment', undefined, 0)}
          </>
        )}
        {checking && fieldInput('width', 'Tolerance ±', '0', 0)}
      </div>
    </>
  );
}

const centerLabel = {
  pass: 'Setting passed',
  violation: 'Setting did not pass',
  unresolved: 'Setting unresolved',
};

const toleranceLabel = {
  pass: 'Full tolerance passed',
  violation: 'Full tolerance did not pass',
  unresolved: 'Full tolerance unresolved',
  budget_exhausted: 'Full tolerance unresolved',
};

const reason: Record<Exclude<NonNullable<EquipmentPoint['reason']>, 'limit_not_passed'>, string> = {
  outside_range: 'Outside the tested range',
  hidden_extrapolation: 'Outside model support',
  execution_block_not_fitted: 'No fit for this block',
  covariance_unresolved: 'Prediction uncertainty could not be verified',
};

export function EquipmentResults({
  read,
  fit,
  response,
}: {
  read: EffectsEquipmentRead;
  fit: EffectsFit;
  response: ResponseEffects;
}) {
  const { result, limited_responses: limits, limit_runs_per_unit, execution_block: block } = read;
  const grid = 'total_points' in result ? result : null;
  const check = 'center' in result ? result : result.pointwise;
  const complete = grid?.pointwise_status === 'optimal' || grid?.pointwise_status === 'infeasible';
  const passed = check?.tolerance.status === 'pass';
  const witness = check?.tolerance.counterexample ?? grid?.rejected_example;
  const labels = Object.entries(limits);
  const sizes = fittedRunsPerUnit(fit);
  function setting(point: EquipmentPoint) {
    return settingFactors(fit)
      .map((name) => {
        const coding = fit.factor_coding[name];
        const unit = coding.kind === 'numeric' ? coding.unit : null;
        return `${name} ${point.natural[name]}${unit ? ` ${unit}` : ''}`;
      })
      .join(' · ');
  }
  function failure(point: EquipmentPoint) {
    if (!point.reason) return 'Prediction unresolved';
    if (point.reason === 'covariance_unresolved') return reason[point.reason];
    const label = point.response_id ? limits[point.response_id] : response.label;
    if (point.reason === 'limit_not_passed') {
      const target = predictionTarget(
        point.response_id ? limit_runs_per_unit[point.response_id] : sizes
      );
      return `${label} · Prediction for ${target} did not pass the limit`;
    }
    return `${label} · ${reason[point.reason]}`;
  }
  function estimate(point: EquipmentPoint) {
    return (
      point.estimate !== null &&
      ` · ${response.label} ${formatMeasurement(point.estimate, response.output_unit?.symbol)}`
    );
  }

  return (
    <div role="status" className="space-y-2 rounded-md border bg-card p-3 wrap-anywhere">
      <h5 className="font-medium">
        {response.label}
        {block && ` · Block ${block}`}
        {sizes && sizes[1] > 1 && ` · Fit uses ${unitSizeText(sizes)}`}
        {grid && ` · ${grid.evaluated_points} of ${grid.total_points} settings checked`}
      </h5>
      {/* eslint-disable-next-line fermplot/no-helper-text -- Prevent a bound error when using a grid winner. */}
      <p className="text-muted-foreground text-xs">
        {predictionScale(fit.scale)} {grid && check && POINTWISE_COVERAGE}
      </p>
      {labels.length ? (
        labels.map(([id, label]) => (
          <p key={id}>
            {label} · Limits for {predictionTarget(limit_runs_per_unit[id])}
          </p>
        ))
      ) : (
        <p>Model support only · No response limits</p>
      )}
      {grid && !complete && (
        <p className="font-medium">
          {grid.pointwise_status === 'unresolved'
            ? 'Some settings are unresolved.'
            : 'Partial search.'}{' '}
          Results are provisional.
        </p>
      )}
      {check ? (
        <>
          <p>
            <strong>
              {grid
                ? complete
                  ? 'Best supported setting'
                  : 'Leading setting checked'
                : centerLabel[check.center.status]}
            </strong>
            {' · '}
            {setting(check.center)}
            {estimate(check.center)}
          </p>
          {check.center.status !== 'pass' && <p>{failure(check.center)}</p>}
          <p>
            {toleranceLabel[check.tolerance.status]}
            {check.center.status === 'pass' &&
              witness &&
              ` · ${failure(witness)} at ${setting(witness)}`}
          </p>
        </>
      ) : (
        <>
          <p>{complete ? 'No setting passed on this grid.' : 'No passing setting found so far.'}</p>
          {witness && (
            <p>
              Example · {failure(witness)} at {setting(witness)}
            </p>
          )}
        </>
      )}
      {grid && check && !passed && (
        <p>
          {grid.robust ? (
            <>
              <strong>
                {grid.robust_status === 'optimal'
                  ? 'Best setting passing full tolerance'
                  : 'Provisional setting passing full tolerance'}
              </strong>
              {' · '}
              {setting(grid.robust)}
              {estimate(grid.robust)}
            </>
          ) : grid.robust_status === 'infeasible' ? (
            'No setting on this grid passed full tolerance.'
          ) : (
            'Search for a setting that passes full tolerance is incomplete.'
          )}
        </p>
      )}
    </div>
  );
}
