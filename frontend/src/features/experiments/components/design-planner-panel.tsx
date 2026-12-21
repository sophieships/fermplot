import { useQueryClient } from '@tanstack/react-query';
import { useId, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { useMatchingPreview } from '@/hooks/use-matching-preview';
import { previewDesign, sizeDesign } from '@/lib/api/endpoints/design-planner';
import type { AnalysisPlanRead } from '@/lib/api/endpoints/experiment-analysis-plan';
import type { DesignCatalogUnit, Factor, PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import { experimentEtag } from '@/lib/api/entity-tag';
import { isAccessRefusal, isAPIError } from '@/lib/api/errors';
import { problemCode, problemDetail } from '@/lib/api/problem';
import { getApiErrorMessage } from '@/lib/error-utils';
import { experimentKeys } from '@/lib/experiment-query-keys';
import { PreviewRefusalSchema } from '@/lib/validation/response-preview.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { useAnalysisPlan } from '../hooks/use-analysis-plan';
import { useDesignCatalog, useDesignFactors } from '../hooks/use-design-pages';
import { type PlannerAdoption, usePlannerAdoption } from '../hooks/use-planner-adoption';
import { useResponseInputRuns } from '../hooks/use-run-instances';
import { useStudyUnitSelection } from '../hooks/use-study-unit-selection';
import { factorUnitLabel } from '../lib/design-utils';
import {
  initialDraft,
  type PlannerDraft,
  plannerRequest,
  plannerResponseLabel,
  plannerTerms,
} from '../lib/planner-draft';
import { previewRefusal } from '../lib/preview-display';
import { DesignUnavailable } from './design-controls';
import { AdoptionDialog } from './design-planner-adoption';
import { PlannerFields } from './design-planner-fields';
import { PlannerHistory } from './design-planner-history';
import { PlannerResults } from './design-planner-results';
import { SizingAnnouncement, SizingResults } from './design-sizing-results';

type Props = { experiment: Experiment; active: boolean; canAdopt: boolean };
type ComparisonProps = Props & { adoption: PlannerAdoption; onDenied: () => void };

function RefreshDesign({ refresh }: { refresh: () => void }) {
  return (
    <Alert variant="warning">
      <AlertDescription layout="row">
        The experiment changed. Refresh the design to compare current settings.
        <Button type="button" size="sm" variant="outline" onClick={refresh}>
          Refresh design
        </Button>
      </AlertDescription>
    </Alert>
  );
}

function PlannerEditor({
  experiment,
  active,
  adoption,
  canAdopt,
  planned,
  consistent,
  factors,
  units,
  plan,
  refresh,
  onDenied,
}: ComparisonProps & {
  planned: PlannedUnit[];
  consistent: boolean;
  factors: Factor[];
  units: DesignCatalogUnit[];
  plan: AnalysisPlanRead;
  refresh: () => void;
}) {
  const sizingReason = useId();
  const recoveryReason = useId();
  const [draft, setDraft] = useState(() => initialDraft(factors, plan, planned));
  const followUp = planned.length > 0;
  const responses = plan.response_options.filter((item) => !item.retired);
  const response =
    responses.find((item) => item.id === draft.response?.id) ??
    (followUp ? undefined : responses[0]);
  function update(patch: Partial<PlannerDraft>) {
    const next = { ...draft, ...patch };
    if (!plannerTerms(factors, next).terms.includes(next.term)) next.term = factors[0].id;
    const responseChanged =
      draft.response?.id !== next.response?.id ||
      draft.response?.scale !== next.response?.scale ||
      draft.response?.unit_symbol !== next.response?.unit_symbol;
    if (responseChanged) next.scale = '';
    const resetUnits = responseChanged || (draft.scale !== '' && draft.scale !== next.scale);
    if (resetUnits) {
      next.noise = [''];
      next.pilot = false;
      next.pilotSd = '';
      next.pilotDf = '';
      next.confidence = '';
    }
    if (resetUnits || draft.term !== next.term || draft.category?.pair !== next.category?.pair) {
      next.change = '';
      next.halfWidth = '';
      next.margin = '';
      next.difference = '';
    }
    setDraft(next);
  }
  if (response !== draft.response) update({ response });
  // Response refreshes can replace results without changing the experiment revision.
  const current =
    consistent && (active || !followUp || !response)
      ? {
          draft,
          generation: adoption.generation,
          canAdopt,
          etag: experimentEtag(experiment),
          context: experiment.context_revision,
          status: experiment.status,
          runs: experiment.run_count,
        }
      : null;
  const preview = useMatchingPreview(current, async (input, signal) => {
    const request = plannerRequest(input.draft, factors);
    if (typeof request === 'string') return { error: request };
    try {
      if ('goal' in request) {
        const { data, etag } = await sizeDesign(experiment.id, request, signal);
        if (
          etag !== input.etag ||
          data.inputs.analysis_scale !== request.analysis_scale ||
          (data.inputs.response_id ?? null) !== (request.response_id ?? null)
        )
          return { changed: true };
        return { sizing: data, etag };
      }
      const { data, etag } = await previewDesign(experiment.id, request, signal);
      const ids = new Set(planned.map((unit) => unit.id));
      if (
        etag !== input.etag ||
        data.response_scale !== (input.draft.response?.scale ?? request.analysis_scale ?? null) ||
        [...data.missing_unit_ids, ...data.pending_unit_ids].some((id) => !ids.has(id))
      )
        return { changed: true };
      return { data, request, etag };
    } catch (error) {
      if (isAccessRefusal(error)) return { denied: true };
      if (isAPIError(error)) {
        if (error.status === 429) {
          const detail = problemDetail(error.body, PreviewRefusalSchema.shape.detail);
          return { error: previewRefusal(error.status, detail).text };
        }
        if (error.status === 413) return { error: 'This design exceeds the preview size limit.' };
        if (problemCode(error.body) === 'invalid_design_proposal_request')
          return { error: 'Check the factor limits, increments and run budget.' };
      }
      return { error: getApiErrorMessage(error) };
    }
  });
  const result = preview.result;
  if (result?.denied) return <DesignUnavailable onDenied={onDenied} />;
  if (result?.changed)
    return (
      <RefreshDesign
        refresh={() => {
          preview.discard();
          refresh();
        }}
      />
    );
  return (
    <section aria-label="Run planner" className="@container min-w-0 space-y-4 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-medium">
          {followUp ? 'Plan follow-up runs' : 'Plan independent runs'}
        </h3>
        {!followUp && (
          <div
            role="group"
            aria-label="Planning question"
            className="flex flex-wrap items-center gap-2"
          >
            {[false, true].map((sizing) => (
              <Button
                key={String(sizing)}
                type="button"
                size="sm"
                variant={draft.sizing === sizing ? 'default' : 'outline'}
                disabled={sizing && !!draft.category}
                aria-describedby={sizing && draft.category ? sizingReason : undefined}
                aria-pressed={draft.sizing === sizing}
                onClick={() => update({ sizing })}
              >
                {sizing ? 'How many runs?' : 'Compare a fixed count'}
              </Button>
            ))}
            {draft.category && (
              <span id={sizingReason} className="text-xs text-muted-foreground">
                Run count sizing requires numeric factors only.
              </span>
            )}
          </div>
        )}
      </div>
      <form
        className="min-w-0 space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          if (current && !preview.busy && !adoption.busy && !adoption.pending) {
            adoption.reset();
            void preview.run(current);
          }
        }}
      >
        <PlannerFields
          factors={factors}
          units={units}
          draft={draft}
          responses={responses}
          update={update}
        />
        {!consistent && <RefreshDesign refresh={refresh} />}
        <div className="flex flex-wrap items-center justify-end gap-2 border-t pt-3">
          {draft.sizing && <SizingAnnouncement sizing={result?.sizing} />}
          {adoption.pending && (
            <span className="text-xs" id={recoveryReason}>
              Select “Recover adoption” above before comparing designs again.
            </span>
          )}
          <Button
            type="submit"
            aria-describedby={adoption.pending ? recoveryReason : undefined}
            disabled={!consistent || preview.busy || adoption.busy || !!adoption.pending}
          >
            {draft.sizing
              ? preview.busy
                ? 'Finding run counts…'
                : 'Find run counts'
              : preview.busy
                ? 'Comparing designs…'
                : 'Compare designs'}
          </Button>
        </div>
      </form>
      {result?.error && (
        <Alert variant="error">
          <AlertDescription>{result.error}</AlertDescription>
        </Alert>
      )}
      {result?.data && (
        <PlannerResults
          key={result.data.digest}
          adoption={canAdopt && active ? adoption : undefined}
          etag={result.etag}
          preview={result.data}
          request={result.request}
          planned={planned}
          responseLabel={plannerResponseLabel(response, result.data.response_scale)}
          factors={factors}
          units={units}
        />
      )}
      {result?.sizing && (
        <SizingResults
          sizing={result.sizing}
          etag={result.etag}
          adoption={canAdopt && active ? adoption : undefined}
          factors={factors}
          units={units}
        />
      )}
    </section>
  );
}

function PlannerComparison({ experiment, active, canAdopt, adoption, onDenied }: ComparisonProps) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const definitions = useDesignFactors(experiment.id, 0, false, active);
  const catalog = useDesignCatalog(active);
  const plan = useAnalysisPlan(experiment.id, 0, active);
  const mixed = definitions.data?.data.factors.some(({ kind }) => kind === 'categorical');
  const initial =
    experiment.status === 'planned' && !experiment.planned_unit_count && !experiment.run_count;
  const home = useResponseInputRuns(
    experiment.id,
    { include_archived: true, limit: 1 },
    active && initial
  );
  const followUp = experiment.planned_unit_count > 0 && !mixed;
  const selection = useStudyUnitSelection(
    experiment.id,
    null,
    experiment.record_revision,
    active && followUp && !!definitions.data,
    { keepOnRevisionChange: true }
  );
  const queries = [
    definitions,
    catalog,
    plan,
    ...(followUp ? [selection] : []),
    ...(initial ? [home] : []),
  ];
  function refresh() {
    void client.invalidateQueries({ queryKey: experimentKeys.detail(scopeKey, experiment.id) });
    void catalog.refetch();
  }
  if (queries.some((query) => isAccessRefusal(query.error)))
    return <DesignUnavailable onDenied={onDenied} />;
  const error = queries.find((query) => query.error)?.error;
  if (error) return <LoadError error={error} onRetry={refresh} />;
  if (
    !definitions.data ||
    !catalog.data ||
    !plan.data ||
    plan.isPlaceholderData ||
    (initial && !home.data) ||
    (followUp && !selection.data)
  )
    return <p role="status">Loading planner…</p>;
  const planned = followUp ? selection.data!.data : [];
  const unitsCurrent =
    !followUp ||
    (!selection.isPlaceholderData &&
      selection.data?.etag === experimentEtag(experiment) &&
      planned.length === experiment.planned_unit_count);
  if (followUp && !planned.length) return <RefreshDesign refresh={refresh} />;
  const homeCurrent =
    !initial ||
    (home.data?.study.record_revision === experiment.record_revision &&
      home.data.study.context_revision === experiment.context_revision);
  if (initial && homeCurrent && home.data?.total)
    return (
      <p role="status" className="text-sm">
        Initial designs require an experiment with no home runs, including archived runs.
      </p>
    );
  const { factors: activeFactors, total } = definitions.data.data;
  const axes = activeFactors.filter(({ kind }) => kind === 'numeric');
  const categories = activeFactors.filter(({ kind }) => kind === 'categorical');
  const factors = [...axes, ...categories];
  if (
    !total ||
    total > 11 ||
    factors.length !== total ||
    factors.some((factor) => factor.retired_at || factor.kind !== factor.active_version.kind)
  )
    return (
      <p role="status" className="text-sm">
        Use 1–11 numeric factors or 1–4 numeric factors with one categorical factor. Review Factors
        to continue.
      </p>
    );
  if (categories.length) {
    const {
      name,
      active_version: { levels },
    } = categories[0];
    if (!initial)
      return (
        <p role="status" className="text-sm">
          Mixed designs require a planned experiment with no active planned units or home runs,
          including archived runs. Follow-ups and repairs require numeric factors only.
        </p>
      );
    if (categories.length !== 1 || !axes.length || axes.length > 4)
      return (
        <p role="status" className="text-sm">
          Mixed designs require one categorical factor and 1–4 numeric factors.
        </p>
      );
    if (!levels || levels.length < 2 || levels.length > 6 || new Set(levels).size !== levels.length)
      return (
        <p role="status" className="text-sm wrap-anywhere">
          {name} needs 2–6 distinct levels for a mixed design.
        </p>
      );
  }
  const document = plan.data.data.current?.document;
  if (document?.factor_strata?.some(({ factor_id }) => factors.some(({ id }) => id === factor_id)))
    return (
      <p role="status" className="text-sm">
        The analysis plan specifies a split plot. This comparison requires independent runs.
      </p>
    );
  const units = catalog.data;
  const labels = factors.map(({ active_version }) => factorUnitLabel(active_version, units));
  if (
    axes.some(
      ({ active_version: version }) =>
        !version.dimensionless && !units.some(({ id }) => id === version.unit_id)
    )
  )
    return (
      <Alert variant="warning">
        <AlertDescription>
          Factor units are unavailable.{' '}
          <Button type="button" size="sm" onClick={refresh}>
            Refresh design
          </Button>
        </AlertDescription>
      </Alert>
    );
  return (
    <PlannerEditor
      key={JSON.stringify([
        experiment.id,
        factors,
        labels,
        document?.effects_model,
        planned.map(({ id, block_label }) => [id, block_label]),
      ])}
      experiment={experiment}
      active={active}
      planned={planned}
      consistent={
        unitsCurrent &&
        homeCurrent &&
        definitions.data.etag === experimentEtag(experiment) &&
        plan.data.etag === definitions.data.etag
      }
      factors={factors}
      units={units}
      plan={plan.data.data}
      refresh={refresh}
      adoption={adoption}
      canAdopt={canAdopt}
      onDenied={onDenied}
    />
  );
}

export default function DesignPlannerPanel(props: Props) {
  const { experiment, active, canAdopt } = props;
  const [denied, setDenied] = useState(false);
  const onDenied = () => setDenied(true);
  const adoption = usePlannerAdoption(experiment.id, onDenied);
  const canCompare =
    (experiment.status === 'planned' &&
      (!experiment.run_count || experiment.planned_unit_count > 0)) ||
    (experiment.status === 'active' && experiment.planned_unit_count > 0);
  if (denied) return <DesignUnavailable />;
  return (
    <div className="min-w-0 space-y-4">
      {(adoption.receipt || (adoption.error && !adoption.target)) && (
        <div ref={adoption.outcome} tabIndex={-1}>
          {adoption.receipt ? (
            <p role="status" className="text-sm text-success">
              Design adopted · Experiment revision {adoption.receipt.result.record_revision}
            </p>
          ) : (
            <Alert variant="error">
              <AlertDescription>{adoption.error}</AlertDescription>
            </Alert>
          )}
        </div>
      )}
      {active && canAdopt && adoption.target && (
        <AdoptionDialog adoption={adoption} target={adoption.target} />
      )}
      <PlannerHistory
        key={adoption.receipt?.receipt_id ?? 'history'}
        experimentId={experiment.id}
        active={active}
        initiallyOpen={!canCompare || !!adoption.receipt}
        onDenied={onDenied}
      />
      {canCompare && <PlannerComparison {...props} adoption={adoption} onDenied={onDenied} />}
    </div>
  );
}
