'use client';

import { Link } from '@tanstack/react-router';
import { LoadError } from '@/components/load-error';
import { Badge } from '@/components/ui/badge';
import type { AnalysisChoicesRead } from '@/lib/api/endpoints/analysis-choices';
import type {
  EffectsFit,
  EffectsRefusal,
  EffectsRefusalReason,
  ResponseEffects,
  StudyEffectsRead,
  WithheldReason,
} from '@/lib/api/endpoints/study-results';
import { countLabel } from '@/lib/count-label';
import { formatMeasurement, formatMeasurementValue, NO_VALUE } from '@/lib/format-measurement';
import { blockLabel, freshnessDetail } from '@/lib/results-display';
import { processStatusMeta } from '@/lib/status';
import { useStudyEffectChoices } from '../hooks/use-study-results';
import { effectsModelLabels } from '../lib/analysis-plan-display';

const EXCLUSION_WORDS = {
  reference: 'reference',
  archived: 'archived',
  unplanned: 'unplanned',
  blank: 'blank',
  unclassified: 'unclassified',
  validation: 'validation',
  levels_missing: 'missing a planned level',
  centre_point_off_grid: 'center point off the grid',
};

const WITHHELD_TEXT: Record<WithheldReason, string> = {
  responses_not_current: 'Fit withheld',
  no_current_values: 'No values yet',
};

const SCALE_LABELS: Record<ResponseEffects['scale'], string> = {
  log: 'Log scale',
  raw: 'Raw scale',
};

const termLabel = (factors: readonly string[]) => (factors.length ? factors.join(' × ') : 'Block');
const resolution = (resolved: boolean) => (resolved ? 'Resolved' : 'Not resolved by this design');
const percent = (fraction: number) => `${formatMeasurementValue(100 * fraction)}%`;

function cellText(refusal: EffectsRefusal): string {
  if (!refusal.factors.length) return `block ${blockLabel(refusal.levels[0] ?? null)}`;
  return refusal.factors
    .map((factor, index) => `${factor} ${refusal.levels[index] ?? NO_VALUE}`)
    .join(' and ');
}

const REFUSAL_TEXT: Record<
  EffectsRefusalReason,
  (refusal: EffectsRefusal, unit: string) => string
> = {
  analysis_plan_missing: () => 'This experiment has no analysis plan revision.',
  undeclared_replicates: (_, unit) =>
    `Run ${unit} has no replicate kind, or is Grouped with no replicate group. In Experiment design, Units, set the Replicate kind of its unit to Independent, or to Grouped with a Replicate group.`,
  replicate_group_inconsistent: (refusal) =>
    `The units in replicate group ${refusal.replicate_group ?? NO_VALUE} do not have the same block and the same planned factor values. In Experiment design, give every unit in the group the same block and the same planned values.`,
  factor_units_differ: (refusal) =>
    `${termLabel(refusal.factors)} mixes ${refusal.units.map((unit) => unit ?? 'dimensionless values').join(' and ')} in its planned levels. Use one unit for all planned levels.`,
  no_factors: () => 'The study has no active factor to model. Add a factor to the design.',
  single_level_factor: (refusal) =>
    `${termLabel(refusal.factors)} has only one planned level, so it has no effect to estimate. Plan at least two levels.`,
  empty_cell: (refusal) => `No unit with a value is at ${cellText(refusal)}.`,
  no_residual_degrees_of_freedom: () =>
    'Too few units have a value to estimate run-to-run variation once every term is fitted. Add replicate units.',
  rank_deficient: (refusal) =>
    `${termLabel(refusal.factors)} repeats the blocks or another factor, so its effect cannot be separated from theirs.`,
  interaction_not_estimable: (refusal) =>
    `The design cannot estimate the ${termLabel(refusal.factors)} interaction in the requested model.`,
  non_finite_response: (_, unit) => `${unit} has a value that is not a finite number.`,
  non_positive_response: (_, unit) =>
    `${unit} has a value at or below zero, which the log scale cannot take.`,
};

function pValue(value: number): string {
  return value < 0.0001 ? '< 0.0001' : value.toFixed(4);
}

type OutlierTest = EffectsFit['outlier_test'];

const OUTLIER_UNAVAILABLE_TEXT: Record<
  Extract<OutlierTest, { kind: 'unavailable' }>['reason'],
  string
> = {
  insufficient_residual_df: 'fewer than two residual degrees of freedom',
  zero_residual_sum_of_squares: 'the residual sum of squares is zero',
  exact_fit_without_one_unit: 'the other runs fit the model exactly',
  no_defined_residuals: 'no unit has a defined standardized residual',
};

function outlierText(test: OutlierTest): string {
  if (test.kind === 'unavailable') {
    return `Outlier test unavailable: ${OUTLIER_UNAVAILABLE_TEXT[test.reason]}`;
  }
  const level = formatMeasurementValue(100 * test.significance_level);
  const p = pValue(test.adjusted_p_value);
  if (test.flagged) {
    const residual = formatMeasurementValue(test.studentized_residual);
    return `Possible outlier at ${level}%: ${test.unit_name} (studentized residual ${residual}, adjusted p ${p})`;
  }
  return `No outlier at ${level}% · largest ${test.unit_name}, adjusted p ${p}`;
}

function TermsTable({ fit, label }: { fit: EffectsFit; label: string }) {
  return (
    <div
      className="overflow-x-auto rounded-md border bg-card"
      role="region"
      aria-label={`Terms for ${label}`}
      tabIndex={0}
    >
      <table className="w-full min-w-[560px] text-left text-sm">
        <thead className="text-muted-foreground border-b text-xs">
          <tr>
            {['Term', 'F', 'df', 'p', 'Resolution'].map((heading) => (
              <th key={heading} scope="col" className="px-3 py-2 font-medium">
                {heading}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y">
          {fit.terms.map((term) => (
            <tr key={termLabel(term.factors)}>
              <th scope="row" className="px-3 py-2 text-left font-medium">
                {termLabel(term.factors)}
              </th>
              <td className="px-3 py-2 font-mono tabular-nums">
                {term.f_statistic === null ? '—' : formatMeasurementValue(term.f_statistic)}
              </td>
              <td className="px-3 py-2 font-mono tabular-nums">
                {term.numerator_df}, {term.denominator_df}
              </td>
              <td className="px-3 py-2 font-mono tabular-nums">{pValue(term.p_value)}</td>
              <td className="px-3 py-2">{resolution(term.resolved)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function EffectsTable({ fit, label, unit }: { fit: EffectsFit; label: string; unit?: string }) {
  const value = (input: number) =>
    fit.scale === 'log' ? `×${formatMeasurementValue(input)}` : formatMeasurement(input, unit);
  const level = (input: string | null, factor: string | null) =>
    factor === null ? blockLabel(input) : (input ?? NO_VALUE);
  return (
    <div
      className="overflow-x-auto rounded-md border bg-card"
      role="region"
      aria-label={`Effects for ${label}`}
      tabIndex={0}
    >
      <table className="w-full min-w-[800px] text-left text-sm">
        <thead className="text-muted-foreground border-b text-xs">
          <tr>
            {[
              'Factor',
              'Level',
              'Estimate',
              `${percent(1 - fit.test_level)} interval`,
              'Resolution threshold',
              `Effect detected ${percent(fit.power)} of the time`,
              'Resolution',
              'Coding',
            ].map((heading) => (
              <th key={heading} scope="col" className="px-3 py-2 font-medium">
                {heading}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y">
          {fit.effects.map((effect) => (
            <tr key={`${effect.factor ?? ''}:${effect.level ?? ''}`}>
              <th scope="row" className="px-3 py-2 text-left font-medium">
                {effect.factor ?? 'Block'}
              </th>
              <td className="px-3 py-2">
                {level(effect.level, effect.factor)} vs {level(effect.reference, effect.factor)}
              </td>
              <td className="px-3 py-2 font-mono tabular-nums">{value(effect.estimate)}</td>
              <td className="px-3 py-2 font-mono tabular-nums">
                {value(effect.low)} to {value(effect.high)}
              </td>
              <td className="px-3 py-2 font-mono tabular-nums">
                {value(effect.resolution_threshold)}
              </td>
              <td className="px-3 py-2 font-mono tabular-nums">
                {value(effect.detectable_effect)}
              </td>
              <td className="px-3 py-2">{resolution(effect.resolved)}</td>
              <td className="px-3 py-2 capitalize">
                {effect.factor === null ? '—' : fit.factor_coding[effect.factor].kind}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CellMeansTable({ fit, label, unit }: { fit: EffectsFit; label: string; unit?: string }) {
  const value = (input: number) => formatMeasurement(input, unit);
  const categorical = fit.factors.filter(
    (factor) => fit.factor_coding[factor].kind === 'categorical'
  );
  return (
    <div
      className="overflow-x-auto rounded-md border bg-card"
      role="region"
      aria-label={`Cell means for ${label}`}
      tabIndex={0}
    >
      <table className="w-full min-w-[560px] text-left text-sm">
        <caption className="border-b px-3 py-2 text-left font-medium">Cell means</caption>
        <thead className="text-muted-foreground border-b text-xs">
          <tr>
            {categorical.map((factor) => (
              <th key={factor} scope="col" className="px-3 py-2 font-medium">
                {factor}
              </th>
            ))}
            <th scope="col" className="px-3 py-2 font-medium">
              Mean
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              {percent(1 - fit.test_level)} interval
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              Units
            </th>
          </tr>
        </thead>
        <tbody className="divide-y">
          {fit.cells.map((cell) => (
            <tr key={JSON.stringify(cell.levels)}>
              {cell.levels.map((level, index) => (
                <td key={categorical[index]} className="px-3 py-2">
                  {level}
                </td>
              ))}
              <td className="px-3 py-2 font-mono tabular-nums">{value(cell.estimate)}</td>
              <td className="px-3 py-2 font-mono tabular-nums">
                {value(cell.low)} to {value(cell.high)}
              </td>
              <td className="px-3 py-2">
                {cell.units}
                {!cell.run && ' · Predicted, not run'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function FitDetail({ fit }: { fit: EffectsFit }) {
  const runCount = fit.units.reduce((total, unit) => total + unit.value_count, 0);
  return (
    <ul className="space-y-1 text-sm">
      <li>
        Residual standard deviation {formatMeasurementValue(fit.residual_sd)}
        {fit.scale === 'log' ? ' (natural log)' : ''} on {fit.residual_df} df ·{' '}
        {countLabel(fit.units.length, 'independent value')} from {countLabel(runCount, 'run')} used
      </li>
      {fit.left_out.length > 0 && (
        <li>Left out for no value: {fit.left_out.map((unit) => unit.unit_name).join(', ')}</li>
      )}
      <li>{outlierText(fit.outlier_test)}</li>
    </ul>
  );
}

function OmittedInteractions({
  interactions,
}: {
  interactions: EffectsFit['omitted_interactions'];
}) {
  return (
    <div className="space-y-2">
      <h4 className="text-sm font-medium">Interactions assumed absent</h4>
      <ul className="divide-y rounded-md border bg-card px-3 text-sm">
        {interactions.map(({ factors, aliases }) => (
          <li key={JSON.stringify(factors)} className="space-y-1 py-2 wrap-anywhere">
            <div className="font-medium">{termLabel(factors)}</div>
            {aliases.length > 0 && (
              <ul>
                {aliases.map(({ levels, with_factors, with_levels, correlation, kind }) => (
                  <li key={JSON.stringify([levels, with_factors, with_levels])}>
                    {termLabel(factors.map((factor, i) => `${factor} (${levels[i] ?? 'linear'})`))}
                    {' · '}
                    {kind === 'full' ? 'Fully aliased with' : 'Partially aliased with'}{' '}
                    {termLabel(
                      with_factors.map((factor, i) => `${factor} (${with_levels[i] ?? 'linear'})`)
                    )}{' '}
                    (r = {formatMeasurementValue(correlation)})
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function WithheldFit({ response }: { response: ResponseEffects }) {
  return (
    <>
      <h4 className="text-sm font-medium">
        {response.withheld && Object.hasOwn(WITHHELD_TEXT, response.withheld)
          ? WITHHELD_TEXT[response.withheld]
          : 'Effect estimates withheld.'}
      </h4>
      {response.not_current.length > 0 && (
        <ul className="divide-y rounded-md border px-3 text-sm">
          {response.not_current.map((run) => (
            <li key={run.run_id} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 py-2">
              <Link
                to="/runs/$id"
                params={{ id: run.run_id }}
                className="text-primary wrap-anywhere underline underline-offset-4"
              >
                {run.run_name}
              </Link>
              <span className="text-muted-foreground">{freshnessDetail(run)}</span>
              {run.refresh_status && (
                <Badge variant="outline">
                  {run.refresh_status === 'running'
                    ? 'Recomputing'
                    : run.refresh_status === 'needed'
                      ? 'Refresh needed'
                      : processStatusMeta(run.refresh_status).label}
                </Badge>
              )}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

function ResponseOutcome({ response }: { response: ResponseEffects }) {
  switch (response.outcome) {
    case 'fitted': {
      const { fit } = response;
      if (fit && (fit.scale === 'log' || fit.scale === 'raw')) {
        const unit = response.output_unit?.symbol;
        return (
          <>
            <h4 className="text-sm font-medium">
              Each {fit.model === 'main_effects' ? 'factor' : 'effect'} judged alone at{' '}
              {percent(1 - fit.test_level)}
            </h4>
            <TermsTable fit={fit} label={response.label} />
            <EffectsTable fit={fit} label={response.label} unit={unit} />
            {fit.omitted_interactions.length > 0 && (
              <OmittedInteractions interactions={fit.omitted_interactions} />
            )}
            <CellMeansTable fit={fit} label={response.label} unit={unit} />
            <FitDetail fit={fit} />
          </>
        );
      }
      return <p className="text-sm">Effect estimates unavailable.</p>;
    }
    case 'refused': {
      const refusal = response.refusal;
      return (
        <p className="text-sm">
          {refusal && Object.hasOwn(REFUSAL_TEXT, refusal.reason)
            ? REFUSAL_TEXT[refusal.reason](refusal, refusal.unit_name ?? NO_VALUE)
            : 'The fit was refused.'}
        </p>
      );
    }
    case 'withheld':
      return <WithheldFit response={response} />;
    default:
      return <p className="text-sm">Effect estimates unavailable.</p>;
  }
}

type Choice = ResponseEffects['choices'][number];
type ChoiceRegister = AnalysisChoicesRead['choices'];

function choiceOrigin(origin: Choice['origin']): string {
  switch (origin.kind) {
    case 'convention':
      return `Convention v${origin.version}`;
    case 'default':
      return `Rule ${origin.rule_id} v${origin.rule_version}`;
    case 'guarantee':
      return 'Guarantee';
    case 'person':
      return origin.actor;
  }
}

function choiceValue(value: Choice['value']): string {
  if (value === 'main_effects' || value === 'two_factor_interactions')
    return effectsModelLabels[value];
  if (
    typeof value === 'object' &&
    value !== null &&
    'test_level' in value &&
    'power' in value &&
    typeof value.test_level === 'number' &&
    typeof value.power === 'number'
  ) {
    const level = formatMeasurementValue(100 * value.test_level);
    const power = formatMeasurementValue(100 * value.power);
    return `${level}% test level · ${power}% power`;
  }
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  return typeof value === 'string' ? value : JSON.stringify(value);
}

function ResponseChoices({
  response,
  register,
}: {
  response: ResponseEffects;
  register: ChoiceRegister;
}) {
  return (
    <details className="rounded-md border px-3 py-2 text-sm">
      <summary className="cursor-pointer font-medium">Choices</summary>
      {response.analysis_plan_revision !== null && (
        <p className="mt-2 font-medium">Analysis plan revision {response.analysis_plan_revision}</p>
      )}
      <dl className="mt-2 divide-y">
        {response.choices.map((choice) => (
          <div key={choice.key} className="grid gap-1 py-2 sm:grid-cols-2">
            <dt className="font-medium">{register[choice.key].label}</dt>
            <dd className="min-w-0 wrap-anywhere">
              {choiceValue(choice.value)}
              <div className="text-muted-foreground text-xs">{choiceOrigin(choice.origin)}</div>
            </dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

function ResponsePanel({
  response,
  register,
}: {
  response: ResponseEffects;
  register?: ChoiceRegister;
}) {
  const exclusions = Object.entries(EXCLUSION_WORDS)
    .filter(([reason]) => response.exclusions[reason])
    .map(([reason, label]) => `${response.exclusions[reason]} ${label}`);
  return (
    <section
      aria-label={`Effects of ${response.label}`}
      className="min-w-0 space-y-3 rounded-md border p-4"
    >
      <header className="space-y-1">
        <h3 className="max-w-full truncate text-base font-medium" title={response.label}>
          {response.label}
        </h3>
        <p className="text-muted-foreground text-sm">
          {Object.hasOwn(SCALE_LABELS, response.scale)
            ? SCALE_LABELS[response.scale]
            : 'Unknown scale'}
        </p>
      </header>
      {exclusions.length > 0 && (
        <p className="text-muted-foreground text-xs">
          Runs not in the model: {exclusions.join(', ')}
        </p>
      )}
      <ResponseOutcome response={response} />
      {register && response.choices.length > 0 && (
        <ResponseChoices response={response} register={register} />
      )}
    </section>
  );
}

export function EffectsView({ effects }: { effects: StudyEffectsRead }) {
  const register = useStudyEffectChoices(
    effects.responses.some((response) => response.choices.length > 0)
  );
  if (!effects.responses.length)
    return (
      <p className="text-muted-foreground rounded-md border p-6 text-sm">No active response.</p>
    );
  return (
    <div className="min-w-0 space-y-4">
      {Boolean(register.error) && (
        <LoadError error={register.error} onRetry={() => void register.refetch()} />
      )}
      {effects.responses.map((response) => (
        <ResponsePanel
          key={response.response_id}
          response={response}
          register={register.data?.choices}
        />
      ))}
    </div>
  );
}
