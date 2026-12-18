import { useMutation } from '@tanstack/react-query';
import { type FormEvent, useId } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  type EffectsFit,
  type EffectsPredictionQuery,
  type ResponseEffects,
  studyResultsAPI,
} from '@/lib/api/endpoints/study-results';
import { getApiErrorMessage } from '@/lib/error-utils';
import { formatMeasurement, formatMeasurementValue } from '@/lib/format-measurement';
import { humanizeCode } from '@/lib/status';
import { designSelectClass } from '../lib/design-utils';
import { percent } from '../lib/effects-display';
import { boundsText, limitText } from './results-effects-candidate';

export function EffectsPredict({
  experimentId,
  factorIds,
  response,
  fit,
}: {
  experimentId: string;
  factorIds: Record<string, string>;
  response: ResponseEffects;
  fit: EffectsFit;
}) {
  const id = useId();
  const request = useMutation({
    mutationFn: (query: EffectsPredictionQuery) =>
      studyResultsAPI.effectsPrediction(experimentId, query),
  });
  const { prediction, reason, limit, blocks_differ: spread } = request.data ?? {};
  const confidence = percent(1 - fit.test_level);
  const unit = response.output_unit?.symbol;
  const fittedUnits = new Set(fit.units.map((item) => item.unit_id));
  const blocks = [
    ...new Set(
      fit.design_points.flatMap((point) =>
        point.block !== null && fittedUnits.has(point.unit_id) ? [point.block] : []
      )
    ),
  ];

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (request.isPending) return;
    const data = new FormData(event.currentTarget);
    const setting = fit.factors.map((factor) => {
      const factorId = factorIds[factor];
      return `${factorId}:${data.get(factorId)}`;
    });
    const block = data.get('block');
    request.mutate({
      response_id: response.response_id,
      setting,
      block: typeof block === 'string' && block ? block : undefined,
    });
  }

  return (
    <section aria-labelledby={id} className="space-y-2 text-sm">
      <h4 id={id} className="font-medium">
        Predict at a setting
      </h4>
      <form onSubmit={submit} onChange={() => request.reset()}>
        <fieldset className="flex flex-wrap items-end gap-3">
          {fit.factors.map((factor) => {
            const coding = fit.factor_coding[factor];
            const field = factorIds[factor];
            const inputId = `${id}-${field}`;
            return (
              <div key={field} className="min-w-0 basis-36 space-y-1">
                <Label htmlFor={inputId}>
                  {factor}
                  {coding.kind === 'numeric' && coding.unit && ` (${coding.unit})`}
                </Label>
                {coding.kind === 'numeric' ? (
                  <Input
                    id={inputId}
                    name={field}
                    type="number"
                    step="any"
                    defaultValue={coding.center}
                    required
                  />
                ) : (
                  <select id={inputId} name={field} className={designSelectClass}>
                    {fit.margins.map(
                      ({ factor: name, level }) =>
                        name === factor &&
                        level !== null && (
                          <option key={level} value={level}>
                            {level}
                          </option>
                        )
                    )}
                  </select>
                )}
              </div>
            );
          })}
          <div className="min-w-0 basis-44 space-y-1">
            <Label htmlFor={`${id}-block`}>Block</Label>
            <select id={`${id}-block`} name="block" className={designSelectClass}>
              <option value="">Average of blocks</option>
              {blocks.map((block) => (
                <option key={block} value={block}>
                  {block}
                </option>
              ))}
            </select>
          </div>
          <Button type="submit" aria-disabled={request.isPending}>
            {request.isPending ? 'Predicting…' : 'Predict'}
          </Button>
        </fieldset>
      </form>
      {request.isError && (
        <p role="alert" className="text-destructive">
          {getApiErrorMessage(request.error)}
        </p>
      )}
      {request.data && (
        <div role="status" className="space-y-1 rounded-md border bg-card p-3">
          {prediction && (
            <>
              <p>Estimate {formatMeasurement(prediction.estimate, unit)}</p>
              <p>
                {confidence} confidence interval for the mean ·{' '}
                {boundsText(prediction.confidence, unit)}
              </p>
              <p>
                {confidence} prediction interval for one new run ·{' '}
                {boundsText(prediction.prediction, unit)}
              </p>
              <p>{prediction.support.message}</p>
            </>
          )}
          {reason && <p>Prediction unavailable · {humanizeCode(reason)}</p>}
          {limit && (
            <p>
              {humanizeCode(limit.verdict)} · {limitText(limit, unit)} · each limit at {confidence}{' '}
              for one new run
              {limit.bounds && ` · ${boundsText(limit.bounds, unit)}`}
            </p>
          )}
          {spread && (
            <p>
              Blocks differ by{' '}
              {spread.ratio === null
                ? formatMeasurement(spread.difference, unit)
                : `a factor of ${formatMeasurementValue(spread.ratio)}`}
              {spread.residual_sd_multiple === null
                ? ' with zero residual variation'
                : ` (${formatMeasurementValue(spread.residual_sd_multiple)} times the residual SD)`}
            </p>
          )}
        </div>
      )}
    </section>
  );
}
