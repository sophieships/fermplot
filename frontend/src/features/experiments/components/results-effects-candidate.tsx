import { useId } from 'react';
import type { EffectsFit, ResponseEffects } from '@/lib/api/endpoints/study-results';
import { formatMeasurement, formatMeasurementValue, NO_VALUE } from '@/lib/format-measurement';
import { humanizeCode } from '@/lib/status';
import { percent } from '../lib/effects-display';

type Candidate = NonNullable<EffectsFit['candidates']>[number];
type Prediction = Candidate['prediction'];
type Limit = Candidate['limits'][number];

export function boundsText(bounds: [number, number], unit?: string | null) {
  return `${formatMeasurementValue(bounds[0])} to ${formatMeasurement(bounds[1], unit)}`;
}

function supportText(support: Prediction['support']) {
  switch (support.status) {
    case 'tested':
      return 'Run design point';
    case 'untested':
      return support.message;
    case 'outside_range':
      return `Outside tested ranges or combinations: ${support.factors?.join(', ')}`;
    case 'hidden_extrapolation':
      return 'Hidden extrapolation';
  }
}

export function limitText({ lower, upper }: Pick<Limit, 'lower' | 'upper'>, unit?: string | null) {
  if (lower === null) return `< ${formatMeasurement(upper, unit)}`;
  if (upper === null) return `> ${formatMeasurement(lower, unit)}`;
  return boundsText([lower, upper], unit);
}

function PredictionCell({
  prediction,
  unit,
  limit,
}: {
  prediction: Prediction;
  unit?: string | null;
  limit?: Limit;
}) {
  const singleBound = limit && (limit.lower === null || limit.upper === null);
  const bounds = singleBound ? prediction.one_sided : prediction.prediction;
  return (
    <>
      <div className="font-mono tabular-nums">{formatMeasurement(prediction.estimate, unit)}</div>
      <div className="font-mono tabular-nums">{boundsText(bounds, unit)}</div>
      <div className="text-muted-foreground text-xs">{supportText(prediction.support)}</div>
    </>
  );
}

export function EffectsCandidates({
  fit,
  response,
}: {
  fit: EffectsFit;
  response: ResponseEffects;
}) {
  const heading = useId();
  if (!fit.candidates?.length) return null;
  return (
    <section aria-labelledby={heading} className="space-y-2 text-sm">
      <h4 id={heading} className="font-medium">
        Candidate for confirmation
      </h4>
      {fit.candidates.some((candidate) => candidate.limits.length > 0) && (
        <p className="text-muted-foreground">
          each limit at {percent(1 - fit.test_level)} for one new run
        </p>
      )}
      {fit.candidates.map((candidate) => (
        <div key={JSON.stringify(candidate.coded)} className="rounded-md border bg-card">
          <dl className="flex flex-wrap gap-x-6 gap-y-2 px-3 py-2">
            {fit.factors.map((factor) => {
              const coded = candidate.coded[factor];
              const coding = fit.factor_coding[factor];
              return (
                <div key={factor}>
                  <dt className="text-muted-foreground text-xs">{factor}</dt>
                  <dd className="font-mono tabular-nums">
                    {coding.kind === 'numeric'
                      ? `${formatMeasurement(Number(candidate.natural[factor]), coding.unit)} (${formatMeasurementValue(Number(coded))} coded)`
                      : coded}
                  </dd>
                </div>
              );
            })}
          </dl>
          <div className="overflow-x-auto">
            <table aria-label="Candidate predictions" className="w-full border-t text-left">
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
                        unit={response.output_unit?.symbol}
                      />
                    </td>
                    {candidate.limits.length > 0 && (
                      <td colSpan={2} className="px-3 py-2">
                        {NO_VALUE}
                      </td>
                    )}
                  </tr>
                )}
                {candidate.limits.map((limit) => (
                  <tr key={limit.response_id}>
                    <th scope="row" className="px-3 py-2 font-medium">
                      {limit.label}
                    </th>
                    <td className="px-3 py-2">
                      {limit.prediction ? (
                        <PredictionCell
                          prediction={limit.prediction}
                          unit={limit.unit}
                          limit={limit}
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
                      <div className="capitalize">{limit.verdict}</div>
                      {limit.bounds && (
                        <div className="font-mono tabular-nums">
                          {boundsText(limit.bounds, limit.unit)}
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
    </section>
  );
}
