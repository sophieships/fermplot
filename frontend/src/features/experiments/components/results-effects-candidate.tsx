import { useId } from 'react';
import { Button } from '@/components/ui/button';
import type { EffectsFit, ResponseEffects } from '@/lib/api/endpoints/study-results';
import {
  comparisonFormatter,
  formatMeasurement,
  formatMeasurementValue,
  type MeasurementFormatter,
  NO_VALUE,
} from '@/lib/format-measurement';
import { humanizeCode } from '@/lib/status';
import {
  comparisonWarning,
  fittedRunsPerUnit,
  POINTWISE_COVERAGE,
  percent,
  predictionScale,
  predictionTarget,
  type RunsPerUnit,
  settingFactors,
} from '../lib/effects-display';
import { confirmationComparisons, predictionComparisons } from '../lib/printed-comparisons';

type Candidate = NonNullable<EffectsFit['candidates']>[number];
type Prediction = Candidate['prediction'];
type Limit = Candidate['limits'][number];
type Confirmation = NonNullable<EffectsFit['confirmations']>[number];

const CONFIRMATION_REASON_TEXT: Record<NonNullable<Confirmation['reason']>, string> = {
  level_not_designed: 'These runs use a factor level that is not in the fitted design.',
  factor_units_differ:
    'These runs plan a factor in a different unit from the fitted runs. Use the same unit for its planned levels.',
  undeclared_replicates:
    'A run has no replicate kind, or is Grouped with no replicate group. In Experiment design, Units, set the Replicate kind of its unit.',
  replicate_group_inconsistent:
    'A replicate group spans settings, blocks or whole plots, or shares a name with a fitted group. Give each group a unique name and one setting, block and whole plot.',
  prediction_out_of_bounds: 'The interval is outside the range the response scale can represent.',
  no_current_values: 'No run has a current value.',
  non_positive_response: 'A zero or negative value prevents a log-scale comparison.',
  censored_result:
    'A censored reading may not be the final response. Its bound alone cannot settle the comparison.',
  execution_block_not_fitted: 'These runs do not identify a block used in the fit.',
};

export function boundsText(
  bounds: [number, number],
  unit?: string | null,
  format: MeasurementFormatter = formatMeasurement
) {
  return `${format(bounds[0])} to ${format(bounds[1], unit)}`;
}

export function outsideSupport(support: Prediction['support']) {
  return support.status === 'hidden_extrapolation' || support.status === 'outside_range';
}

function supportText(support: Prediction['support'], groupedRuns = 1) {
  switch (support.status) {
    case 'tested':
      return 'Run design point';
    case 'untested':
      return support.message;
    case 'outside_range':
      return `${groupedRuns > 1 ? 'Representative setting shown · At least one grouped setting is outside' : 'Outside'} tested ranges or combinations: ${support.factors?.join(', ')}`;
    case 'hidden_extrapolation':
      return 'Hidden extrapolation';
  }
}

export function limitText(
  { lower, upper }: Pick<Limit, 'lower' | 'upper'>,
  unit?: string | null,
  inclusive = false
) {
  const suffix = unit ? ` ${unit}` : '';
  if (lower === null) return `${inclusive ? '≤' : '<'} ${upper}${suffix}`;
  if (upper === null) return `${inclusive ? '≥' : '>'} ${lower}${suffix}`;
  return `${lower} to ${upper}${suffix}`;
}

function PredictionCell({
  prediction,
  sizes,
  confidence,
  unit,
  limit,
  format,
}: {
  prediction: Prediction;
  sizes: RunsPerUnit;
  confidence: string;
  unit?: string | null;
  limit?: Limit;
  format: MeasurementFormatter;
}) {
  const singleBound = limit && (limit.lower === null || limit.upper === null);
  const bounds = singleBound ? prediction.one_sided : prediction.prediction;
  return (
    <>
      <div className="font-mono tabular-nums">{format(prediction.estimate, unit)}</div>
      <div className="font-mono tabular-nums">
        {bounds ? boundsText(bounds, unit, format) : '—'}
      </div>
      <div className="text-muted-foreground text-xs">
        {bounds
          ? `${confidence} ${singleBound ? 'one-sided ' : ''}bounds for ${predictionTarget(sizes)}`
          : 'Withheld · no measurable residual variation'}
      </div>
      <div className="text-muted-foreground text-xs">{supportText(prediction.support)}</div>
    </>
  );
}

function Setting({
  fit,
  setting,
  block,
}: {
  fit: EffectsFit;
  setting: Pick<Candidate, 'natural' | 'coded'>;
  block?: string | null;
}) {
  return (
    <dl className="flex flex-wrap gap-x-6 gap-y-2 px-3 py-2">
      {block != null && (
        <div>
          <dt className="text-muted-foreground text-xs">Block</dt>
          <dd className="font-medium wrap-anywhere">{block}</dd>
        </div>
      )}
      {settingFactors(fit).map((factor) => {
        const coded = setting.coded[factor];
        const coding = fit.factor_coding[factor];
        return (
          <div key={factor}>
            <dt className="text-muted-foreground text-xs">{factor}</dt>
            <dd className="font-mono tabular-nums wrap-anywhere">
              {coded === undefined
                ? setting.natural[factor]
                : coding.kind === 'numeric'
                  ? `${setting.natural[factor]}${coding.unit ? ` ${coding.unit}` : ''} (${formatMeasurementValue(Number(coded))} coded)`
                  : coded}
            </dd>
          </div>
        );
      })}
    </dl>
  );
}

function blocksText(blocks?: string[]) {
  return blocks?.length
    ? ` in ${blocks.length === 1 ? 'block' : 'blocks'} ${blocks.join(', ')}`
    : '';
}

function searchMessage(refusal: NonNullable<EffectsFit['candidate_refusal']>, target: string) {
  const { reason, response_labels, response_runs_per_unit, blocks, out_of_bounds_blocks } = refusal;
  const labels =
    response_labels
      .map((label, i) => {
        const sizes = response_runs_per_unit?.[i];
        return sizes ? `${label} using ${predictionTarget(sizes)}` : label;
      })
      .join(', ') || 'the limited response';
  const limits = `the ${response_labels.length > 1 ? 'limits' : 'limit'} for ${labels}`;
  const condition = response_labels.length ? ` that meets ${limits}` : '';
  const failedSearch = blocks?.length
    ? `The search found no supported candidate${condition}${blocksText(blocks)}.`
    : null;
  const outOfBounds =
    reason === 'prediction_out_of_bounds' || out_of_bounds_blocks?.length
      ? `An optimum${condition}${blocksText(out_of_bounds_blocks)} has a prediction or interval that exceeds the supported numeric range.`
      : null;
  switch (reason) {
    case 'execution_block_required':
      return [`Give unlabeled runs a block label to predict ${target}.`, outOfBounds, failedSearch]
        .filter(Boolean)
        .join(' ');
    case 'prediction_out_of_bounds':
      return [outOfBounds, failedSearch].filter(Boolean).join(' ');
    case 'exploratory_model':
      return 'Automatic candidate search requires all factors in the model.';
    case 'split_plot_candidate_search':
      return 'Candidate search is unavailable for split plots.';
    case 'limited_response_not_fitted':
      return `Could not fit ${labels} for the candidate search.`;
    case 'prediction_interval_too_wide':
      return response_labels
        .map(
          (label, i) =>
            `The prediction interval for ${predictionTarget(response_runs_per_unit?.[i])} cannot fit inside the required range for ${label}.`
        )
        .join(' ');
    case 'no_feasible_setting':
      return failedSearch ?? `The search found no supported setting that meets ${limits}.`;
  }
}

type CandidateProps = {
  fit: EffectsFit;
  response: ResponseEffects;
  onCheck?: (natural: Candidate['natural'], block: string | null) => void;
};

function Candidates({ fit, response, onCheck, sizes }: CandidateProps & { sizes: RunsPerUnit }) {
  const heading = useId();
  const { candidates = [], candidate_refusal: refusal } = fit;
  if (!candidates.length && !refusal) return null;
  const confidence = percent(1 - fit.test_level);
  const continuous = fit.factors.some((factor) => fit.factor_coding[factor].kind === 'numeric');
  return (
    <section aria-labelledby={heading} className="space-y-2 text-sm">
      <h4 id={heading} className="font-medium">
        Candidate for confirmation
      </h4>
      {/* eslint-disable-next-line fermplot/no-helper-text -- Prevent a bound error after selecting a candidate. */}
      <p className="text-muted-foreground">
        {candidates.length > 0 &&
          `${response.label} · ${predictionScale(fit.scale)} ${POINTWISE_COVERAGE}`}
        {refusal && (
          <span className="block">{searchMessage(refusal, predictionTarget(sizes))}</span>
        )}
      </p>
      {!!candidates.length && continuous && (
        <p>
          Recheck rounded settings before running. Rounding can change support or limit verdicts.
        </p>
      )}
      {candidates.map((candidate) => (
        <div
          key={JSON.stringify([candidate.prediction.block, candidate.coded])}
          className="rounded-md border bg-card"
        >
          <Setting fit={fit} setting={candidate} block={candidate.prediction.block} />
          {continuous && onCheck && (
            <Button
              type="button"
              className="mx-3 mb-2"
              size="sm"
              variant="outline"
              onClick={() => onCheck(candidate.natural, candidate.prediction.block)}
            >
              Check settings
            </Button>
          )}
          <div className="overflow-x-auto">
            <table
              aria-label={
                candidate.prediction.block === null
                  ? 'Candidate predictions'
                  : `Candidate predictions for block ${candidate.prediction.block}`
              }
              className="w-full border-t text-left"
            >
              <thead className="text-muted-foreground border-b text-xs">
                <tr>
                  {(candidate.limits.length > 0
                    ? ['Response', 'Prediction and bounds', 'Limit', 'Verdict and bounds']
                    : ['Response', 'Prediction and bounds']
                  ).map((label) => (
                    <th key={label} scope="col" className="px-3 py-2 font-medium">
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y align-top">
                {!candidate.limits.some((limit) => limit.response_id === response.response_id) && (
                  <tr>
                    <th scope="row" className="px-3 py-2 font-medium">
                      {response.label}
                    </th>
                    <td className="px-3 py-2">
                      <PredictionCell
                        prediction={candidate.prediction}
                        sizes={sizes}
                        confidence={confidence}
                        unit={response.output_unit?.symbol}
                        format={comparisonFormatter(
                          predictionComparisons({ prediction: candidate.prediction })
                        )}
                      />
                    </td>
                    {candidate.limits.length > 0 && (
                      <td colSpan={2} className="px-3 py-2">
                        {NO_VALUE}
                      </td>
                    )}
                  </tr>
                )}
                {candidate.limits.map((limit) => {
                  const format = comparisonFormatter(
                    predictionComparisons({ prediction: limit.prediction, limit })
                  );
                  return (
                    <tr key={limit.response_id}>
                      <th scope="row" className="px-3 py-2 font-medium">
                        {limit.label}
                      </th>
                      <td className="px-3 py-2">
                        {limit.prediction ? (
                          <PredictionCell
                            prediction={limit.prediction}
                            sizes={
                              limit.response_id === response.response_id
                                ? sizes
                                : limit.prediction.runs_per_unit
                            }
                            confidence={confidence}
                            unit={limit.unit}
                            limit={limit}
                            format={format}
                          />
                        ) : (
                          <span className="text-muted-foreground">
                            {limit.reason && humanizeCode(limit.reason)}
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2 font-mono tabular-nums">
                        {limitText(limit, limit.unit)}
                      </td>
                      <td className="px-3 py-2">
                        <div className="capitalize">
                          {limit.prediction && outsideSupport(limit.prediction.support)
                            ? 'Outside model support'
                            : limit.verdict}
                        </div>
                        {limit.bounds && (
                          <div className="font-mono tabular-nums">
                            {boundsText(limit.bounds, limit.unit, format)}
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      ))}
    </section>
  );
}

function ConfirmationGroup({
  fit,
  group,
  sizes,
  unit,
}: {
  fit: EffectsFit;
  group: Confirmation;
  sizes: RunsPerUnit;
  unit?: string | null;
}) {
  const prediction = group.prediction;
  const interval = prediction?.interval;
  const count = group.units;
  const warning = comparisonWarning(group, sizes);
  const limit = group.runs[0]?.limits[0];
  const format = comparisonFormatter(confirmationComparisons(group));
  return (
    <div className="rounded-md border bg-card">
      <Setting fit={fit} setting={group} block={group.block} />
      <dl className="flex flex-wrap gap-x-6 gap-y-2 border-t px-3 py-2">
        <div>
          <dt className="text-muted-foreground text-xs">Runs with values</dt>
          <dd className="font-mono tabular-nums">{group.m}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground text-xs">
            {fit.scale === 'log' ? 'Geometric mean' : 'Arithmetic mean'}
          </dt>
          <dd className="font-mono tabular-nums">
            {group.mean === null ? 'Unknown' : format(group.mean, unit)}
          </dd>
        </div>
        {prediction && (
          <div>
            <dt className="text-muted-foreground text-xs">Predicted</dt>
            <dd className="font-mono tabular-nums">{format(prediction.estimate, unit)}</dd>
          </div>
        )}
        <div>
          <dt className="text-muted-foreground text-xs">
            {interval && count
              ? `${percent(1 - fit.test_level)} for ${predictionTarget(sizes, count)}`
              : 'Prediction interval'}
          </dt>
          <dd className="font-mono tabular-nums">
            {interval ? boundsText(interval, unit, format) : 'Unavailable'}
          </dd>
          {group.reason && (
            <dd className="text-muted-foreground text-xs">
              {CONFIRMATION_REASON_TEXT[group.reason]}
            </dd>
          )}
        </div>
        {group.inside !== null && (
          <div className="self-end">
            <dt className="sr-only">Comparison</dt>
            <dd>{group.inside ? 'Inside' : 'Outside'}</dd>
          </div>
        )}
      </dl>
      {warning && <p className="px-3 pb-2 font-medium">{warning}</p>}
      {prediction && prediction.support.status !== 'tested' && (
        <p className="text-muted-foreground wrap-anywhere px-3 pb-2 text-xs">
          {supportText(prediction.support, group.runs.length)}
        </p>
      )}
      <div className="overflow-x-auto">
        <table aria-label="Confirmation results" className="w-full border-t text-left">
          <thead className="text-muted-foreground border-b text-xs">
            <tr>
              <th scope="col" className="px-3 py-2 font-medium">
                Run
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Value
              </th>
              {limit && (
                <th scope="col" className="px-3 py-2 font-medium">
                  Limit {limitText(limit, unit, true)}
                </th>
              )}
            </tr>
          </thead>
          <tbody className="divide-y">
            {group.runs.map((run) => (
              <tr key={run.run_id}>
                <th scope="row" className="wrap-anywhere px-3 py-2 font-medium">
                  {run.run_name}
                </th>
                <td className="px-3 py-2 font-mono tabular-nums">
                  {run.value === null ? 'Unknown' : format(run.value, unit)}
                </td>
                {run.limits.map((result) => (
                  <td key={limitText(result)} className="px-3 py-2 capitalize">
                    {result.verdict}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function EffectsCandidates({ fit, response, onCheck }: CandidateProps) {
  const heading = useId();
  const sizes = fittedRunsPerUnit(fit);
  return (
    <>
      <Candidates fit={fit} response={response} onCheck={onCheck} sizes={sizes} />
      {!!fit.confirmations?.length && (
        <section aria-labelledby={heading} className="space-y-2 text-sm">
          <h4 id={heading} className="font-medium">
            Confirmation runs
          </h4>
          {fit.confirmations.map((group) => (
            <ConfirmationGroup
              key={group.runs[0]?.run_id}
              fit={fit}
              group={group}
              sizes={sizes}
              unit={response.output_unit?.symbol}
            />
          ))}
        </section>
      )}
    </>
  );
}
