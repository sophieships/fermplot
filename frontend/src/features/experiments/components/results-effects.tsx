import { Link } from '@tanstack/react-router';
import { type ReactNode, useId, useState } from 'react';
import { ChoiceDetails } from '@/components/choice-details';
import { LoadError } from '@/components/load-error';
import { Badge } from '@/components/ui/badge';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import { useAnalysisChoices } from '@/hooks/use-analysis-choices';
import type { AnalysisChoicesRead } from '@/lib/api/endpoints/analysis-choices';
import type {
  EffectsFit,
  EffectsRefusal,
  EffectsRefusalReason,
  ResponseEffects,
  StudyEffectsRead,
} from '@/lib/api/endpoints/study-results';
import { countLabel } from '@/lib/count-label';
import { formatMeasurementValue, NO_VALUE } from '@/lib/format-measurement';
import { blockLabel, freshnessDetail } from '@/lib/results-display';
import { processStatusMeta } from '@/lib/status';
import {
  formatPValue,
  percent,
  responseStatus,
  termLabel,
  WITHHELD_TEXT,
} from '../lib/effects-display';
import { blockSpreadFormatter, intervalFormatter } from '../lib/printed-comparisons';
import { OmittedTerms } from './results-effects-aliases';
import { EffectsCandidates } from './results-effects-candidate';
import { CanonicalAnalysis } from './results-effects-canonical';
import { EffectsTable } from './results-effects-comparisons';
import { EquivalenceResults, EquivalenceScorecard } from './results-effects-equivalence';
import { FitChecksDetail } from './results-effects-fit-checks';
import { ResultsEffectsPlots } from './results-effects-plots';
import { ScreeningResults } from './results-effects-screening';
import { TermsTable } from './results-effects-terms';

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

const SCALE_LABELS: Record<ResponseEffects['scale'], string> = {
  log: 'Log scale',
  raw: 'Raw scale',
};

function cellText(refusal: EffectsRefusal): string {
  if (!refusal.factors.length) return `block ${blockLabel(refusal.levels[0] ?? null)}`;
  return refusal.factors
    .map((factor, index) => `${factor} ${refusal.levels[index] ?? NO_VALUE}`)
    .join(' and ');
}

const REFUSAL_TEXT: Record<
  EffectsRefusalReason,
  (refusal: EffectsRefusal, unit: string, choices: ResponseEffects['choices']) => string
> = {
  model_factor_unavailable: () =>
    'A selected factor is no longer active. Revise the model to use active factors.',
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
    `The design cannot estimate ${termLabel(refusal.factors)} separately from earlier terms.`,
  omitted_factor_confounded: (refusal, _, choices) => {
    const terms = choices.find((choice) => choice.key === 'effects_model_terms')?.value;
    const model = terms && typeof terms === 'object' && 'model' in terms ? terms.model : terms;
    const advice =
      model === 'two_factor_interactions' || model === 'full_quadratic'
        ? 'Try fitting main effects only or add runs that vary the factors independently.'
        : 'Add runs that vary them independently.';
    return `The runs cannot separate the selected effects from the excluded factors (${refusal.factors.join(', ')}). ${advice}`;
  },
  interaction_not_estimable: (refusal) =>
    `The design cannot estimate the ${termLabel(refusal.factors)} interaction in the requested model.`,
  comparison_family_too_large: () =>
    'The response has too many correlated level comparisons to compute its adjusted intervals.',
  split_plot_whole_factor_varies: (refusal) =>
    `${termLabel(refusal.factors)} varies within a whole plot.`,
  split_plot_unequal_size: () => 'Whole plots have different numbers of planned units.',
  split_plot_missing_unit: () =>
    'Every whole plot needs a label and a unit with a response at each sub-plot setting.',
  split_plot_factor_strata: () =>
    'Mark every active factor as whole plot or sub-plot, with at least one of each.',
  split_plot_requires_all_factors: () =>
    'Split-plot models require every active factor. Select all factors in the analysis plan.',
  split_plot_with_blocks: () => 'Split plots cannot also use additive blocks.',
  split_plot_unbalanced_treatments: () =>
    'Every treatment combination needs equal replication within its stratum.',
  split_plot_no_error_df: () => 'Both strata need error degrees of freedom.',
  split_plot_quadratic_not_estimable: () =>
    'The split-plot design cannot estimate the requested quadratic.',
  non_finite_response: (_, unit) => `${unit} has a value that is not a finite number.`,
  non_positive_response: (_, unit) =>
    `${unit} has a value at or below zero, which the log scale cannot take.`,
};

type OutlierTest = EffectsFit['outlier_test'];

const OUTLIER_UNAVAILABLE_TEXT: Record<
  Extract<OutlierTest, { kind: 'unavailable' }>['reason'],
  string
> = {
  insufficient_residual_df: 'fewer than two residual degrees of freedom',
  zero_residual_sum_of_squares: 'the residual sum of squares is zero',
  exact_fit_without_one_unit: 'the other runs fit the model exactly',
  no_defined_residuals: 'no unit has a defined standardized residual',
  split_plot: 'the fit uses whole plots',
};

function outlierText(test: OutlierTest): string {
  if (test.kind === 'unavailable') {
    return `Outlier test unavailable: ${OUTLIER_UNAVAILABLE_TEXT[test.reason]}`;
  }
  const level = formatMeasurementValue(100 * test.significance_level);
  const p = formatPValue(test.adjusted_p_value, test.significance_level);
  if (test.flagged) {
    const residual = formatMeasurementValue(test.studentized_residual);
    return `Possible outlier at ${level}%: ${test.unit_name} (studentized residual ${residual}, adjusted p ${p})`;
  }
  return `No outlier at ${level}% · largest ${test.unit_name}, adjusted p ${p}`;
}

function CellMeansTable({ fit, label, unit }: { fit: EffectsFit; label: string; unit?: string }) {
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
          {fit.cells.map((cell) => {
            const format = intervalFormatter(cell);
            return (
              <tr key={JSON.stringify(cell.levels)}>
                {cell.levels.map((level, index) => (
                  <td key={categorical[index]} className="px-3 py-2">
                    {level}
                  </td>
                ))}
                <td className="px-3 py-2 font-mono tabular-nums">{format(cell.estimate, unit)}</td>
                <td className="px-3 py-2 font-mono tabular-nums">
                  {format(cell.low, unit)} to {format(cell.high, unit)}
                </td>
                <td className="px-3 py-2">
                  {cell.units}
                  {!cell.run && ' · Predicted, not run'}
                </td>
              </tr>
            );
          })}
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
        Residual standard deviation {blockSpreadFormatter(fit)(fit.residual_sd)}
        {fit.scale === 'log' ? ' (natural log)' : ''} on {fit.residual_df} df ·{' '}
        {countLabel(fit.units.length, fit.whole_plot_error ? 'unit' : 'independent value')} from{' '}
        {countLabel(runCount, 'run')} used
      </li>
      {fit.whole_plot_error && (
        <li>
          Whole-plot error sum of squares{' '}
          {formatMeasurementValue(fit.whole_plot_error.sum_of_squares)} on {fit.whole_plot_error.df}{' '}
          df
        </li>
      )}
      {fit.left_out.length > 0 && (
        <li>Left out for no value: {fit.left_out.map((unit) => unit.unit_name).join(', ')}</li>
      )}
      <li>{outlierText(fit.outlier_test)}</li>
    </ul>
  );
}

function WithheldFit({ response }: { response: ResponseEffects }) {
  const censored = response.exclusions.censored_response ?? 0;
  return (
    <>
      <h4 className="text-sm font-medium">
        {response.withheld && Object.hasOwn(WITHHELD_TEXT, response.withheld)
          ? WITHHELD_TEXT[response.withheld]
          : 'Effect estimates withheld.'}
      </h4>
      {censored > 0 && (
        <p className="text-muted-foreground text-xs">
          {censored} censored {censored === 1 ? 'unit' : 'units'}
        </p>
      )}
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

function ResponseOutcome({
  response,
  settings,
}: {
  response: ResponseEffects;
  settings?: ReactNode;
}) {
  switch (response.outcome) {
    case 'fitted': {
      const { fit } = response;
      if (fit && (fit.scale === 'log' || fit.scale === 'raw')) {
        const unit = response.output_unit?.symbol;
        if ('kind' in fit) {
          return (
            <>
              <ScreeningResults fit={fit} unit={unit} />
              <OmittedTerms fit={fit} />
            </>
          );
        }
        return (
          <>
            <h4 className="text-sm font-medium">
              Type II ANOVA · Each {fit.model === 'main_effects' ? 'factor' : 'term'} judged alone
              at {percent(1 - fit.test_level)}
            </h4>
            <TermsTable fit={fit} label={response.label} />
            <FitChecksDetail fit={fit} unit={unit} />
            {settings ?? <EffectsCandidates fit={fit} response={response} />}
            {fit.canonical_analysis && (
              <CanonicalAnalysis analysis={fit.canonical_analysis} fit={fit} />
            )}
            <EffectsTable fit={fit} label={response.label} unit={unit} />
            <EquivalenceResults fit={fit} unit={unit} />
            <OmittedTerms fit={fit} />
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
            ? REFUSAL_TEXT[refusal.reason](refusal, refusal.unit_name ?? NO_VALUE, response.choices)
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

function ResponsePanel({
  response,
  register,
  plotsOpen,
  action,
  settings,
}: {
  response: ResponseEffects;
  register?: AnalysisChoicesRead;
  plotsOpen: boolean;
  action?: ReactNode;
  settings?: ReactNode;
}) {
  const exclusions = Object.entries(EXCLUSION_WORDS)
    .filter(([reason]) => response.exclusions[reason])
    .map(([reason, label]) => `${response.exclusions[reason]} ${label}`);
  const unexecuted = response.exclusions.unexecuted ?? 0;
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
        {action}
      </header>
      {exclusions.length > 0 && (
        <p className="text-muted-foreground text-xs">
          Runs not in the model: {exclusions.join(', ')}
        </p>
      )}
      {unexecuted > 0 && (
        <p className="text-muted-foreground text-xs">
          {unexecuted} unexecuted {unexecuted === 1 ? 'unit' : 'units'}
        </p>
      )}
      <ResponseOutcome response={response} settings={settings} />
      {register && response.choices.length > 0 && (
        <ChoiceDetails
          choices={response.choices}
          register={register}
          analysisPlanRevision={response.analysis_plan_revision}
        />
      )}
      {response.outcome === 'fitted' && response.fit && !('kind' in response.fit) && (
        <ResultsEffectsPlots
          fit={response.fit}
          label={response.label}
          unit={response.output_unit?.symbol}
          defaultOpen={plotsOpen}
        />
      )}
    </section>
  );
}

export function EffectsView({
  effects,
  responseAction,
  responseSettings,
}: {
  effects: Pick<StudyEffectsRead, 'responses'>;
  responseAction?: (response: ResponseEffects) => ReactNode;
  responseSettings?: (response: ResponseEffects) => ReactNode;
}) {
  const { responses } = effects;
  const register = useAnalysisChoices(responses.some((response) => response.choices.length > 0));
  const group = useId();
  const [filter, setFilter] = useState('all');
  const [selectedId, select] = useState<string>();
  if (!responses.length)
    return (
      <p className="text-muted-foreground rounded-md border p-6 text-sm">No active response.</p>
    );
  const fitted = responses.filter((item) => item.outcome === 'fitted');
  const canFilter = fitted.length > 0 && fitted.length < responses.length;
  const visible =
    !canFilter || filter === 'all'
      ? responses
      : filter === 'fitted'
        ? fitted
        : responses.filter((item) => item.outcome !== 'fitted');
  const response = visible.find((item) => item.response_id === selectedId) ?? visible[0];
  return (
    <div className="min-w-0 space-y-4">
      {Boolean(register.error) && (
        <LoadError error={register.error} onRetry={() => void register.refetch()} />
      )}
      {responses.length > 1 && (
        <>
          <EquivalenceScorecard responses={responses} />
          <section aria-label="Responses" className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-medium">
                Responses{' '}
                <span className="text-muted-foreground">
                  · {fitted.length} of {responses.length} fitted
                </span>
              </h3>
              {canFilter && (
                <ToggleGroup
                  type="single"
                  variant="segmented"
                  aria-label="Filter responses"
                  value={filter}
                  onValueChange={(value) => {
                    if (value) setFilter(value);
                  }}
                >
                  <ToggleGroupItem value="all">All</ToggleGroupItem>
                  <ToggleGroupItem value="fitted">Fitted</ToggleGroupItem>
                  <ToggleGroupItem value="unavailable">Unavailable</ToggleGroupItem>
                </ToggleGroup>
              )}
            </div>
            <div
              role="radiogroup"
              aria-label="Selected response"
              className="grid max-h-44 grid-cols-[repeat(auto-fit,minmax(min(100%,14rem),1fr))] gap-1 overflow-y-auto"
            >
              {visible.map((item) => (
                <label
                  key={item.response_id}
                  className="flex cursor-pointer items-center gap-2 rounded-md border px-3 py-2 text-sm hover:bg-muted has-checked:border-primary has-checked:bg-accent has-focus-visible:ring-2 has-focus-visible:ring-ring has-focus-visible:ring-inset"
                >
                  <input
                    type="radio"
                    name={group}
                    checked={item === response}
                    onChange={() => select(item.response_id)}
                    aria-label={item.label}
                    aria-describedby={`${group}-${item.response_id}`}
                    className="shrink-0 accent-primary"
                  />
                  <span className="min-w-0 wrap-anywhere">
                    <span className="block font-medium">{item.label}</span>
                    <span
                      id={`${group}-${item.response_id}`}
                      className="text-muted-foreground block text-xs"
                    >
                      {responseStatus(item)}
                    </span>
                  </span>
                </label>
              ))}
            </div>
          </section>
        </>
      )}
      <ResponsePanel
        key={response.response_id}
        response={response}
        register={register.data}
        plotsOpen={responses.length <= 3}
        action={responseAction?.(response)}
        settings={responseSettings?.(response)}
      />
    </div>
  );
}
