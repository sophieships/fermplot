import { Link } from '@tanstack/react-router';
import { lazy, Suspense, useId, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Badge } from '@/components/ui/badge';
import type { AnalysisPlanRevision } from '@/lib/api/endpoints/experiment-analysis-plan';
import { isAccessRefusal } from '@/lib/api/errors';
import { effectsModelLabels } from '@/lib/choice-display';
import { countLabel } from '@/lib/count-label';
import { formatTimestamp } from '@/lib/format-timestamp';
import { cn } from '@/lib/utils';
import { useAnalysisPlan } from '../hooks/use-analysis-plan';
import {
  controlLabel,
  effectsSuggestionLabel,
  factorCodingLabels,
  factorCodingSuggestionLabel,
  firstUseLabel,
  modelSelectionLabel,
  type PlanResponse,
  planChangeLabel,
  planResponseLabel,
  primaryQuestionLabels,
  responseLimitLabel,
} from '../lib/analysis-plan-display';
import { DesignPageNav, DesignUnavailable } from './design-controls';

function controlTone(control: AnalysisPlanRevision['control']) {
  if (control?.status === 'ambiguous') return 'text-warning';
  return control?.status === 'identified' ? undefined : 'text-muted-foreground';
}

const AnalysisPlanRevisionDialog = lazy(() => import('./analysis-plan-revision-dialog'));

function RevisionEntry({
  revision,
  experimentId,
  factorNames,
  responses,
}: {
  revision: AnalysisPlanRevision;
  experimentId: string;
  factorNames: ReadonlyMap<string, string>;
  responses: ReadonlyMap<string, PlanResponse>;
}) {
  const results = Object.values(revision.results_evidence);
  const earliest = results.reduce<string | null>((first, { first_result_at }) => {
    return first === null || Date.parse(first_result_at) < Date.parse(first)
      ? first_result_at
      : first;
  }, null);
  return (
    <li className="space-y-1.5 px-3 py-3 text-sm [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-medium">Revision {revision.revision}</span>
        {revision.after_results && (
          <Badge variant="status" tone="caution">
            Revised after results were available
          </Badge>
        )}
        {revision.correction && <Badge variant="secondary">Correction</Badge>}
      </div>
      <p className="text-muted-foreground text-xs">
        <time dateTime={revision.created_at}>{formatTimestamp(revision.created_at)}</time>
        {' · '}
        {revision.actor}
        {' · '}
        {revision.cause === 'first_use' ? firstUseLabel(revision.first_use_operation) : 'Revised'}
      </p>
      {revision.after_results && earliest && (
        <p className="text-muted-foreground text-xs">
          {countLabel(results.length, 'response')} with results · Earliest result{' '}
          <time dateTime={earliest}>{formatTimestamp(earliest)}</time>
          {revision.changed_fields.some(
            ({ path }) =>
              path === '/document/equivalence_targets' || path === '/document/response_limits'
          ) &&
            ` · ${Object.keys(revision.results_evidence)
              .map((id) => planResponseLabel(responses.get(id)))
              .join(', ')}`}
        </p>
      )}
      {!revision.changed_fields.some(({ path }) => path === '/control') && (
        <p className={controlTone(revision.control)}>Control: {controlLabel(revision.control)}</p>
      )}
      {revision.changed_fields.length > 0 && (
        <ul className="space-y-1">
          {revision.changed_fields.map((field) => (
            <li
              key={field.path}
              className={field.path === '/control' ? controlTone(revision.control) : undefined}
            >
              {planChangeLabel(field, factorNames, responses)}
            </li>
          ))}
        </ul>
      )}
      {Object.entries(revision.results_evidence).map(([responseId, evidence]) =>
        evidence.effects_refusal ? (
          <p key={responseId} className="text-warning">
            {planResponseLabel(responses.get(responseId))} Effects before revision{' '}
            {revision.revision} unavailable ·{' '}
            {evidence.effects_refusal === 'prepared_payload_too_large'
              ? 'Result exceeded the size limit'
              : evidence.effects_refusal === 'prepared_cohort_over_capacity'
                ? 'Too many runs'
                : 'Incomplete set of runs'}
          </p>
        ) : null
      )}
      {Object.entries(revision.effects_captures).map(([responseId, captureId]) => (
        <Link
          key={captureId}
          to="/experiments/$id"
          params={{ id: experimentId }}
          search={{ tab: 'results', effectsCapture: captureId }}
          className="text-primary block underline underline-offset-4"
        >
          {planResponseLabel(responses.get(responseId))} Effects before revision {revision.revision}
        </Link>
      ))}
      {revision.correction_evidence && <p>Correction evidence: {revision.correction_evidence}</p>}
      {revision.reason && <p>Reason: {revision.reason}</p>}
    </li>
  );
}

export function DesignAnalysisPlanPanel({
  experimentId,
  active,
  readOnlyReason,
}: {
  experimentId: string;
  active: boolean;
  readOnlyReason: string | null;
}) {
  const heading = useId();
  const [offset, setOffset] = useState(0);
  const query = useAnalysisPlan(experimentId, offset, active);
  const snapshot = query.error ? undefined : query.data;
  const plan = snapshot?.data;
  const current = plan?.current;
  const factorNames = new Map(plan?.model_factors.map(({ id, name }) => [id, name]));
  const responses = new Map(plan?.response_options.map((item) => [item.id, item]));
  const limits = current?.document.response_limits ?? [];
  const selection = current && modelSelectionLabel(current.document, factorNames);
  const availableVersion =
    plan && current && plan.current_convention_version > current.convention_version
      ? plan.current_convention_version
      : null;
  return (
    <section aria-labelledby={heading} className="min-w-0 space-y-4 border-t pt-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 id={heading} className="text-sm font-medium">
            Analysis plan
          </h3>
          {plan?.missing_declarations.includes('primary_question') && (
            <Badge variant="status" tone="caution">
              Primary question not set
            </Badge>
          )}
        </div>
        <Suspense>
          <AnalysisPlanRevisionDialog
            experimentId={experimentId}
            target={
              snapshot &&
              current &&
              !readOnlyReason &&
              !query.isPlaceholderData &&
              !query.isFetching
                ? {
                    etag: snapshot.etag,
                    document: current.document,
                    factors: plan.model_factors,
                    availableVersion,
                    effectsSuggestion: plan.effects_model_suggestion,
                    codingSuggestions: plan.effects_factor_coding_suggestions,
                    equivalence_factors: plan.equivalence_factors,
                    response_options: plan.response_options,
                  }
                : undefined
            }
          />
        </Suspense>
      </div>
      {isAccessRefusal(query.error) ? (
        <DesignUnavailable />
      ) : query.error ? (
        <LoadError error={query.error} onRetry={() => void query.refetch()} />
      ) : query.isPending ? (
        <p role="status" className="text-muted-foreground text-sm">
          Loading analysis plan…
        </p>
      ) : null}
      {plan && !current && <p className="text-muted-foreground text-sm">Not started</p>}
      {plan && current && (
        <>
          <dl className="grid gap-3 rounded-md border bg-card p-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <dt className="text-muted-foreground text-xs">Revision</dt>
              <dd className="mt-1 font-mono tabular-nums">{current.revision}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground text-xs">Primary question</dt>
              <dd className="mt-1">
                {primaryQuestionLabels[current.document.primary_question ?? '']}
              </dd>
            </div>
            <div>
              <dt className="text-muted-foreground text-xs">Effects model</dt>
              <dd className="mt-1">
                {current.document.effects_model
                  ? effectsModelLabels[current.document.effects_model]
                  : effectsSuggestionLabel(plan.effects_model_suggestion)}
                {selection && <div className="wrap-anywhere">{selection}</div>}
              </dd>
            </div>
            <div>
              <dt className="text-muted-foreground text-xs">Pinned convention</dt>
              <dd className="mt-1 flex flex-wrap items-center gap-2">
                Version {current.convention_version}
                {availableVersion !== null && (
                  <Badge variant="outline">Version {availableVersion} available</Badge>
                )}
              </dd>
            </div>
            <div className="col-span-full [overflow-wrap:anywhere]">
              <dt className="text-muted-foreground text-xs">Control</dt>
              <dd className={cn('mt-1', controlTone(current.control))}>
                {controlLabel(current.control)}
              </dd>
            </div>
            {plan.effects_factor_coding_suggestions.map(({ factor_id, name, coding }) => {
              const selected = current.document.factor_codings?.find(
                (item) => item.factor_id === factor_id
              )?.coding;
              return (
                <div key={factor_id}>
                  <dt className="text-muted-foreground text-xs">{name}</dt>
                  <dd className="mt-1">
                    {selected ? factorCodingLabels[selected] : factorCodingSuggestionLabel(coding)}
                  </dd>
                </div>
              );
            })}
          </dl>
          {limits.length > 0 && (
            <div className="space-y-2">
              <h4 className="text-sm font-medium">Response limits</h4>
              <ul className="divide-y rounded-md border bg-card">
                {limits.map((item) => {
                  const response = responses.get(item.response_id);
                  return (
                    <li
                      key={item.response_id}
                      className="px-3 py-2 text-sm [overflow-wrap:anywhere]"
                    >
                      {planResponseLabel(response)} ·{' '}
                      {responseLimitLabel(item, response?.unit_symbol)}
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
          <div className="space-y-2" aria-busy={query.isFetching}>
            <h4 className="text-sm font-medium">History</h4>
            <ol className="divide-y rounded-md border bg-card">
              {plan.revisions.map((revision) => (
                <RevisionEntry
                  key={revision.id}
                  revision={revision}
                  experimentId={experimentId}
                  factorNames={factorNames}
                  responses={responses}
                />
              ))}
            </ol>
            <DesignPageNav
              offset={plan.offset}
              total={plan.total}
              disabled={query.isFetching}
              label="Analysis plan history pages"
              onChange={setOffset}
            />
          </div>
        </>
      )}
    </section>
  );
}
