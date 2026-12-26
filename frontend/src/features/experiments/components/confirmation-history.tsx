import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useEffect, useRef, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { TablePagination } from '@/components/table-pagination';
import { Button } from '@/components/ui/button';
import {
  type Confirmation,
  experimentConfirmationsAPI,
} from '@/lib/api/endpoints/experiment-confirmations';
import { experimentDesignAPI, type PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import type { EffectsPrediction, StudyEffectsRead } from '@/lib/api/endpoints/study-results';
import { isAccessRefusal, ValidationError } from '@/lib/api/errors';
import { effectsModelLabels } from '@/lib/choice-display';
import { countLabel } from '@/lib/count-label';
import {
  formatMeasurement,
  formatMeasurementBounds,
  formatMeasurementValue,
} from '@/lib/format-measurement';
import { formatTimestamp } from '@/lib/format-timestamp';
import { retryUnlessRefused } from '@/lib/query-client';
import { humanizeCode } from '@/lib/status';
import { useCurrentUser } from '@/providers/auth-provider';
import { modelSelectionLabel } from '../lib/analysis-plan-display';
import { plannedUnitLabel } from '../lib/design-utils';
import { percent, predictionTarget, singleRunWarning } from '../lib/effects-display';
import { DesignUnavailable } from './design-controls';
import { boundsText, limitText, outsideSupport } from './results-effects-candidate';

const unavailable: Record<NonNullable<Confirmation['reason']>, string> = {
  unit_retired: 'Planned unit retired',
  binding_closed: 'Run unassigned. This check is permanently closed.',
  response_retired: 'Response retired',
  response_changed: 'Response definition or unit changed',
  run_archived: 'Run archived',
  setting_changed: 'Run settings differ from the saved plan',
  result_not_current: 'Result is out of date',
  censored_result: 'Unresolved censoring at the reporting limit',
  no_numeric_result: 'No numeric result',
  non_positive_response: 'Log response is zero or negative',
};

function responseUnit(review: NonNullable<EffectsPrediction['confirmation']>) {
  return (
    review.output_unit?.symbol ??
    review.balance_unit ??
    (review.output_dimensionless ? 'dimensionless' : null)
  );
}

export function PredictionFacts({
  result,
  saved = false,
  format = formatMeasurement,
}: {
  result: EffectsPrediction;
  saved?: boolean;
  format?: typeof formatMeasurement;
}) {
  const { confirmation: review, prediction: point, limit } = result;
  if (!review || !point?.prediction) return null;
  const names = new Map(review.factor_values.map((item) => [item.factor_id, item.factor_name]));
  const unit = responseUnit(review);
  const warning = !saved && singleRunWarning(point.runs_per_unit);
  return (
    <div className="space-y-2 text-sm wrap-anywhere">
      <div className="space-y-1">
        <p className="font-medium">
          {saved ? 'Original prediction' : `${review.response_label} · Predicted`}{' '}
          {formatMeasurement(point.estimate, unit)}
        </p>
        <p>
          {percent(review.confidence_level)} prediction interval for{' '}
          {predictionTarget(point.runs_per_unit, 1)} · {boundsText(point.prediction, unit, format)}
        </p>
        {warning && <p className="font-medium">{warning}</p>}
        {saved && limit && (
          <p>
            Original forecast ·{' '}
            {outsideSupport(point.support) ? 'Outside model support' : humanizeCode(limit.verdict)}{' '}
            · {limit.lower !== null && limit.upper !== null && 'Limits '}
            {limitText(limit, unit, false, format)}
            {limit.bounds && (limit.lower === null || limit.upper === null) && (
              <>
                {' '}
                · {percent(review.confidence_level)} lower bound {format(limit.bounds[0], unit)} ·{' '}
                {percent(review.confidence_level)} upper bound {format(limit.bounds[1], unit)}
              </>
            )}
          </p>
        )}
        <p
          className={
            outsideSupport(point.support) ? 'font-medium text-destructive' : 'text-muted-foreground'
          }
        >
          {point.support.message}
        </p>
      </div>
      <dl className="grid grid-cols-[repeat(auto-fit,minmax(min(10rem,100%),1fr))] gap-2 border-y py-2">
        {review.factor_values.map((factor) => (
          <div key={factor.factor_id}>
            <dt className="text-xs text-muted-foreground">{factor.factor_name}</dt>
            <dd className="font-medium whitespace-pre-wrap tabular-nums">
              {factor.value_numeric ?? factor.value_categorical}
              {factor.unit_symbol
                ? ` ${factor.unit_symbol}`
                : factor.dimensionless
                  ? ' (dimensionless)'
                  : ''}
            </dd>
          </div>
        ))}
        {point.block !== null && (
          <div>
            <dt className="text-xs text-muted-foreground">Block</dt>
            <dd className="font-medium whitespace-pre-wrap">{point.block}</dd>
          </div>
        )}
      </dl>
      <div className="space-y-1 text-xs">
        <p>
          {saved ? 'Original model' : 'Model'} · {effectsModelLabels[review.model]} v
          {review.model_version} · Plan revision {review.analysis_plan_revision}
        </p>
        <p>
          {modelSelectionLabel(review, names)} · {review.scale === 'log' ? 'Log' : 'Raw'} scale
        </p>
        <p className="text-muted-foreground">
          Response version {review.spec_version} · Convention {review.convention_version}
        </p>
      </div>
    </div>
  );
}

function comparisonFormatter({ original, observed }: Confirmation): typeof formatMeasurement {
  const values = new Set(
    [
      observed,
      original.limit?.lower,
      original.limit?.upper,
      ...(original.limit?.bounds ?? []),
      ...(original.prediction?.prediction ?? []),
    ].filter((v): v is number => v != null)
  );
  return (value, unit) => {
    if (value == null) return formatMeasurement(value, unit);
    const rounded = Number(formatMeasurementValue(value));
    const peers = [...values].filter(
      (v) => v !== value && Number(formatMeasurementValue(v)) === rounded
    );
    if (!peers.length) return formatMeasurement(value, unit);
    // Pairwise rounding can hide another difference when three values coincide on screen.
    let displayed = value;
    if (peers.length === 1) {
      const [a, b] = formatMeasurementBounds(value, peers[0]).map(Number);
      if (Number.isFinite(a) && a !== b) displayed = a;
    }
    return unit ? `${displayed} ${unit}` : String(displayed);
  };
}

function outcome(item: Confirmation, format: typeof formatMeasurement) {
  const { confirmation, limit } = item.original;
  if (item.status === 'awaiting_result') return 'Awaiting result';
  if (
    item.status === 'compared' &&
    item.observed !== null &&
    item.inside !== null &&
    confirmation
  ) {
    const unit = responseUnit(confirmation);
    return (
      <>
        Current observation {format(item.observed, unit)} · {item.inside ? 'Inside' : 'Outside'}{' '}
        original interval
        {limit && item.meets_original_limit !== null && (
          <span className="block">
            Observation {item.meets_original_limit ? 'met' : 'did not meet'} original{' '}
            {limit.lower !== null && limit.upper !== null ? 'limits' : 'limit'} (
            {limitText(limit, unit, true, format)})
          </span>
        )}
      </>
    );
  }
  return item.reason ? `Unavailable · ${unavailable[item.reason]}` : 'Comparison unavailable';
}

function SavedCheck({
  item,
  unit,
  live,
  justSaved,
}: {
  item: Confirmation;
  unit: PlannedUnit;
  live?: StudyEffectsRead;
  justSaved: boolean;
}) {
  const response = live?.responses.find((row) => row.response_id === item.original.response_id);
  const fit = response?.fit;
  const format = comparisonFormatter(item);
  const warning =
    item.status !== 'unavailable' && singleRunWarning(item.original.prediction?.runs_per_unit);
  return (
    <details className="py-2 wrap-anywhere" open={justSaved}>
      <summary className="cursor-pointer rounded-sm p-1 focus-visible:outline-2 focus-visible:outline-ring">
        <span className="font-medium">
          {plannedUnitLabel(unit)} · {item.original.confirmation?.response_label}
        </span>
        <span className="block pl-4">{outcome(item, format)}</span>
        {warning && <span className="block pl-4 font-medium">{warning}</span>}
        <span className="block pl-4 text-xs text-muted-foreground">
          Experiment revision {item.record_revision} ·{' '}
          <time className="inline-block" dateTime={item.created_at}>
            {formatTimestamp(item.created_at)}
          </time>
        </span>
      </summary>
      <div className="space-y-2 px-1 pt-2 sm:pl-5">
        {item.analysis_result_id && (
          <p className="text-xs text-muted-foreground">
            Current result ID · {item.analysis_result_id}
          </p>
        )}
        <PredictionFacts result={item.original} saved format={format} />
        <p className="text-xs">
          {fit && !('kind' in fit) ? (
            <>
              Current model · {effectsModelLabels[fit.model]} v{fit.model_version} · Plan revision{' '}
              {response.analysis_plan_revision}
            </>
          ) : (
            'Current fit unavailable'
          )}
        </p>
        <div className="flex flex-wrap items-center gap-x-3">
          {unit.label && <span>Unit position {unit.position}</span>}
          {item.run_id ? (
            <Link
              to="/runs/$id"
              params={{ id: item.run_id }}
              className="text-primary underline underline-offset-4"
            >
              View assigned run
            </Link>
          ) : (
            item.status === 'awaiting_result' && <span>No run assigned</span>
          )}
        </div>
      </div>
    </details>
  );
}

async function readPage(id: string, offset: number, signal: AbortSignal) {
  const { data, etag } = await experimentConfirmationsAPI.list(id, offset, signal);
  const ids = data.confirmations.map((item) => item.unit_id);
  const units = new Map<string, PlannedUnit>();
  if (ids.length) {
    const page = await experimentDesignAPI.units(
      id,
      { unit_ids: ids, include_retired: true },
      { signal }
    );
    for (const unit of page.data.units) units.set(unit.id, unit);
    if (page.etag !== etag || ids.some((id) => !units.has(id))) {
      throw new ValidationError('The design changed. Reload the saved predictions.', null);
    }
  }
  return { ...data, units };
}

export function ConfirmationHistory({
  experimentId,
  live,
  savedRevision,
  onDenied,
}: {
  experimentId: string;
  live?: StudyEffectsRead;
  savedRevision?: string;
  onDenied: () => void;
}) {
  const { scopeKey } = useCurrentUser();
  const [offset, setOffset] = useState(0);
  const refresh = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (savedRevision) refresh.current?.focus();
  }, [savedRevision]);
  const page = useQuery({
    queryKey: ['experiment', scopeKey, experimentId, 'design', 'confirmations', offset],
    queryFn: ({ signal }) => readPage(experimentId, offset, signal),
    retry: retryUnlessRefused,
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: true,
  });
  if (isAccessRefusal(page.error)) return <DesignUnavailable onDenied={onDenied} />;
  if (page.error)
    return (
      <>
        {savedRevision && (
          <p role="status" className="text-sm">
            Saved at revision {savedRevision}
          </p>
        )}
        <LoadError error={page.error} onRetry={() => void page.refetch()} />
      </>
    );
  const data = page.data;
  return (
    <div className="min-w-0 space-y-2 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span role="status">
          {savedRevision && offset === 0
            ? `Saved at revision ${savedRevision}`
            : page.isFetching
              ? 'Loading predictions…'
              : data &&
                (data.total ? countLabel(data.total, 'saved prediction') : 'No saved predictions.')}
        </span>
        <Button
          type="button"
          ref={refresh}
          size="sm"
          variant="outline"
          aria-disabled={page.isFetching}
          onClick={() => {
            if (!page.isFetching) void page.refetch();
          }}
        >
          Refresh
        </Button>
      </div>
      {data && (
        <>
          <div className="divide-y">
            {data.confirmations.map((item) => (
              <SavedCheck
                key={item.unit_id}
                item={item}
                unit={data.units.get(item.unit_id)!}
                live={live}
                justSaved={item.record_revision === savedRevision}
              />
            ))}
          </div>
          <TablePagination
            label="Saved predictions"
            limit={data.limit}
            total={data.total}
            offset={data.offset}
            onOffsetChange={(next) => {
              setOffset(next);
              refresh.current?.focus();
            }}
          />
        </>
      )}
    </div>
  );
}
