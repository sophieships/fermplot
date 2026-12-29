import { useMutation } from '@tanstack/react-query';
import { type FormEvent, useId, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import { requireVersionedPage } from '@/lib/api/endpoints/experiment-design';
import {
  type EffectsEquipmentRequest,
  type EffectsFit,
  type EffectsPrediction,
  type EffectsPredictionQuery,
  type ResponseEffects,
  type StudyEffectsRead,
  studyResultsAPI,
} from '@/lib/api/endpoints/study-results';
import { isAccessRefusal } from '@/lib/api/errors';
import { getApiErrorMessage } from '@/lib/error-utils';
import { comparisonFormatter } from '@/lib/format-measurement';
import { humanizeCode } from '@/lib/status';
import { designSelectClass } from '../lib/design-utils';
import {
  factorLevels,
  POINTWISE_COVERAGE,
  percent,
  predictionScale,
  predictionTarget,
  settingFactors,
} from '../lib/effects-display';
import {
  blockSpreadComparisons,
  blockSpreadText,
  predictionComparisons,
} from '../lib/printed-comparisons';
import {
  boundsText,
  EffectsCandidates,
  limitText,
  outsideSupport,
} from './results-effects-candidate';
import { EquipmentResults, equipmentRequest, NumericFields } from './results-effects-equipment';

const modes = ['Prediction', 'Tolerance', 'Equipment increments'] as const;
type Mode = (typeof modes)[number];
const action: Record<Mode, string> = {
  Prediction: 'Predict',
  Tolerance: 'Check tolerance',
  'Equipment increments': 'Search settings',
};

type Setting = Omit<EffectsPredictionQuery, 'response_id'> & { setting: string[] };

export type ConfirmationOffer = {
  query: Setting & { response_id: string };
  etag: string;
  result: EffectsPrediction;
};

const confirmationUnavailable: Record<
  NonNullable<EffectsPrediction['confirmation_reason']>,
  string
> = {
  execution_block_required: 'Choose an execution block.',
  factor_units_differ: 'Current factor units differ from the fitted design.',
  unsupported_precision: 'Use at most 38 digits and 18 decimal places per factor value.',
  undeclared_level: 'A factor level is no longer declared.',
  no_measurable_residual_variation: 'No measurable residual variation for a confirmation interval.',
};

function PredictionResult({
  response,
  result,
  confidence,
  primary,
}: {
  response: ResponseEffects;
  result: EffectsPrediction;
  confidence: string;
  primary: boolean;
}) {
  const { prediction, reason, limit, blocks_differ: spread } = result;
  const confirmationReason = primary && result.confirmation_reason;
  const unit = response.output_unit?.symbol;
  const unsupported = prediction && outsideSupport(prediction.support);
  const format = comparisonFormatter([
    ...predictionComparisons(result),
    ...blockSpreadComparisons(
      spread,
      response.fit && 'residual_sd' in response.fit ? response.fit.residual_sd : null
    ),
  ]);
  const target = predictionTarget(prediction?.runs_per_unit);
  const fit = response.fit;
  const numeric =
    fit?.model === 'main_effects' && !('kind' in fit)
      ? fit.factors.filter((name) => fit.factor_coding[name].kind === 'numeric')
      : [];
  const center =
    prediction && numeric.length > 0 && numeric.every((name) => prediction.coded[name] === 0);
  return (
    <div className="space-y-1 rounded-md border bg-card p-3">
      <h5 className="font-medium">{response.label}</h5>
      {/* eslint-disable-next-line fermplot/no-helper-text -- Prevent a bound error when interpreting the mean or a selected setting. */}
      <p className="text-muted-foreground text-xs">
        {prediction && predictionScale(response.scale)}{' '}
        {prediction && primary && POINTWISE_COVERAGE}
        {center &&
          ' With main effects alone, curvature can bias the center mean even without a warning.'}
      </p>
      {prediction && (
        <>
          <p>Estimate {format(prediction.estimate, unit)}</p>
          <div className="grid gap-x-4 gap-y-1 text-pretty sm:grid-cols-2">
            <p>
              {confidence} confidence interval for the mean ·{' '}
              {prediction.confidence
                ? boundsText(prediction.confidence, unit, format)
                : 'Withheld · no measurable residual variation'}
            </p>
            {prediction.prediction && (
              <p>
                {confidence} prediction interval for {target} ·{' '}
                {boundsText(prediction.prediction, unit, format)}
              </p>
            )}
          </div>
          <p className={unsupported ? 'font-medium text-destructive' : undefined}>
            {prediction.support.message}
          </p>
          {confirmationReason ? (
            <p>Confirmation unavailable · {confirmationUnavailable[confirmationReason]}</p>
          ) : (
            prediction.prediction === null &&
            (prediction.confidence === null ? (
              <p>Prediction interval withheld · no measurable residual variation.</p>
            ) : (
              <p>Choose a block to predict {target}.</p>
            ))
          )}
        </>
      )}
      {reason && <p>Prediction unavailable · {humanizeCode(reason)}</p>}
      {limit && (!prediction || limit.bounds) && (
        <p>
          {unsupported ? 'Outside model support' : humanizeCode(limit.verdict)} ·{' '}
          {limitText(limit, unit)}
          {limit.bounds && ` · each limit at ${confidence} for ${target}`}
          {limit.bounds && ` · ${boundsText(limit.bounds, unit, format)}`}
        </p>
      )}
      {spread && (
        <p>
          Blocks differ by {blockSpreadText(spread, format, unit)}
          {spread.residual_sd_multiple === null
            ? ' with zero residual variation'
            : ` (${format(spread.residual_sd_multiple)} times the residual SD)`}
        </p>
      )}
    </div>
  );
}

export function EffectsPredict({
  effects,
  response,
  fit,
  onReview,
  onDenied,
}: {
  effects: StudyEffectsRead;
  response: ResponseEffects;
  fit: EffectsFit;
  onReview?: (offer: ConfirmationOffer, finish: (discard: boolean) => void) => void;
  onDenied?: () => void;
}) {
  const id = useId();
  const form = useRef<HTMLFormElement>(null);
  const reviewButton = useRef<HTMLButtonElement>(null);
  const { factor_ids: factorIds } = effects;
  const factors = settingFactors(fit);
  const binding = effects.equipment?.[response.response_id];
  const [mode, setMode] = useState<Mode>('Prediction');
  const grid = mode === 'Equipment increments';
  const checking = mode !== 'Prediction';
  const equipment = useMutation({
    mutationFn: async (body: EffectsEquipmentRequest) => {
      const read = await studyResultsAPI.effectsEquipment(effects.experiment_id, body);
      if (
        read.response_id !== body.response_id ||
        read.inputs_digest !== body.inputs_digest ||
        read.execution_block !== body.execution_block
      ) {
        throw new Error('The analysis changed. Reload Effects before checking these settings.');
      }
      return read;
    },
  });
  const request = useMutation({
    mutationKey: [
      'effects-prediction',
      effects.experiment_id,
      response.response_id,
      effects.record_revision,
    ],
    onError: (error) => {
      if (isAccessRefusal(error)) onDenied?.();
    },
    mutationFn: (setting: Setting) => {
      const limits = new Set(
        fit.candidate_refusal?.limited_response_ids ??
          fit.candidates?.flatMap((candidate) => candidate.limits.map((limit) => limit.response_id))
      );
      const ids = new Set([response.response_id, ...limits]);
      return Promise.all(
        [...ids].map(async (response_id) => {
          const target = effects.responses.find((item) => item.response_id === response_id);
          const query = { ...setting, response_id };
          const read = await studyResultsAPI.effectsPrediction(effects.experiment_id, query);
          if (
            read.notModified ||
            !target ||
            read.data.response_id !== response_id ||
            read.data.inputs_digest !== target.inputs_digest ||
            (limits.has(response_id) && !read.data.limit)
          ) {
            throw new Error('The analysis changed. Reload Effects before checking these settings.');
          }
          const { data: result, etag } = read;
          const offer =
            response_id === response.response_id &&
            etag &&
            result.confirmation &&
            result.prediction?.prediction &&
            result.prediction.runs === 1 &&
            result.prediction.block === (query.block ?? null)
              ? { result, query, etag: requireVersionedPage(effects.experiment_id, read).etag }
              : null;
          return { response: target, result, offer };
        })
      );
    },
  });
  const confidence = percent(1 - fit.test_level);
  const offer = request.data?.[0].offer;
  const fittedUnits = new Set(fit.units.map((item) => item.unit_id));
  const blocks = [
    ...new Set(
      fit.design_points.flatMap((point) =>
        point.block !== null && fittedUnits.has(point.unit_id) ? [point.block] : []
      )
    ),
  ];
  const blocked = fit.terms.some((term) => term.factors.length === 0);
  const showBlock = blocked || (!checking && blocks.length > 0);

  const active = checking ? equipment : request;
  function reset() {
    request.reset();
    equipment.reset();
  }

  function prefill(natural: Record<string, string>, block: string | null) {
    const target = form.current!;
    reset();
    if (grid) setMode('Tolerance');
    const blockInput = target.elements.namedItem('block') as HTMLSelectElement | null;
    if (blockInput) blockInput.value = block ?? (blocked ? '' : (blocks[0] ?? ''));
    for (const factor of factors) {
      const input = target.elements.namedItem(factorIds[factor]) as
        | HTMLInputElement
        | HTMLSelectElement;
      input.value = natural[factor];
    }
    const focus = () => target.querySelector('input')?.focus();
    if (grid) requestAnimationFrame(focus);
    else focus();
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (active.isPending) return;
    const data = new FormData(event.currentTarget);
    if (checking && binding) {
      equipment.mutate(
        equipmentRequest(data, effects, response.response_id, binding.inputs_digest, grid)
      );
      return;
    }
    const setting = factors.map((factor) => {
      const factorId = factorIds[factor];
      return `${factorId}:${data.get(factorId)}`;
    });
    const block = data.get('block');
    request.mutate({
      setting,
      block: typeof block === 'string' && block ? block : undefined,
    });
  }

  return (
    <>
      <EffectsCandidates fit={fit} response={response} onCheck={prefill} />
      <section aria-labelledby={id} className="space-y-2 text-sm">
        <h4 id={id} className="font-medium">
          Predict at a setting
        </h4>
        {binding && (
          <div role="group" aria-label="Setting check" className="flex flex-wrap gap-2">
            {modes.map((option) =>
              option === 'Equipment increments' && fit.model !== 'full_quadratic' ? null : (
                <Button
                  key={option}
                  type="button"
                  size="sm"
                  variant={mode === option ? 'default' : 'outline'}
                  aria-pressed={mode === option}
                  onClick={() => {
                    reset();
                    setMode(option);
                  }}
                >
                  {option}
                </Button>
              )
            )}
          </div>
        )}
        {grid && binding && (
          <p>
            {binding.objective === 'maximize' ? 'Maximize' : 'Minimize'} {response.label} · Use a
            positive increment that divides each range exactly.
          </p>
        )}
        <form ref={form} onSubmit={submit} onChange={reset}>
          <fieldset className="flex flex-wrap items-end gap-3">
            {factors.map((factor, index) => {
              const coding = fit.factor_coding[factor];
              const field = factorIds[factor];
              const inputId = `${id}-${field}`;
              return (
                <div
                  key={field}
                  className={
                    grid
                      ? 'w-full space-y-1'
                      : checking
                        ? 'min-w-0 basis-72 space-y-1'
                        : 'min-w-0 basis-56 space-y-1'
                  }
                >
                  {coding.kind === 'numeric' ? (
                    <NumericFields
                      inputId={inputId}
                      field={field}
                      factor={factor}
                      coding={coding}
                      grid={grid}
                      checking={checking}
                      levels={
                        grid
                          ? fit.design_points.flatMap((point) =>
                              fittedUnits.has(point.unit_id) ? [point.levels[index]] : []
                            )
                          : []
                      }
                    />
                  ) : (
                    <>
                      <Label htmlFor={inputId}>{factor}</Label>
                      <select id={inputId} name={field} className={designSelectClass}>
                        {factorLevels(fit, factor).map((level) => (
                          <option key={level} value={level}>
                            {level}
                          </option>
                        ))}
                      </select>
                    </>
                  )}
                </div>
              );
            })}
            {showBlock && (
              <div className="min-w-0 basis-44 space-y-1">
                <Label htmlFor={`${id}-block`}>Block</Label>
                <select
                  id={`${id}-block`}
                  name="block"
                  className={designSelectClass}
                  required={checking && binding?.block_required}
                >
                  {blocked && (
                    <option value="">{checking ? 'Choose a block' : 'Average of blocks'}</option>
                  )}
                  {blocks.map((block) => (
                    <option key={block} value={block}>
                      {block}
                    </option>
                  ))}
                </select>
              </div>
            )}
            <Button type="submit" aria-disabled={active.isPending}>
              {active.isPending ? (checking ? 'Checking…' : 'Predicting…') : action[mode]}
            </Button>
          </fieldset>
        </form>
        {active.isError && (
          <p role="alert" className="text-destructive">
            {getApiErrorMessage(active.error)}
          </p>
        )}
        {equipment.data && <EquipmentResults read={equipment.data} fit={fit} response={response} />}
        {request.data && (
          <div role="status" className="space-y-2">
            {request.data.map(({ response: target, result }) => (
              <PredictionResult
                key={target.response_id}
                response={target}
                result={result}
                confidence={confidence}
                primary={target.response_id === response.response_id}
              />
            ))}
          </div>
        )}
        {offer && onReview && (
          <Button
            type="button"
            size="sm"
            ref={reviewButton}
            onClick={() =>
              onReview(offer, (discard) => {
                if (discard) request.reset();
                requestAnimationFrame(() => {
                  const trigger = discard
                    ? form.current?.querySelector('button')
                    : reviewButton.current;
                  trigger?.focus();
                });
              })
            }
          >
            Review confirmation run
          </Button>
        )}
      </section>
    </>
  );
}
