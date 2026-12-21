import { useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { useMatchingPreview } from '@/hooks/use-matching-preview';
import { previewDesign, sizeDesign } from '@/lib/api/endpoints/design-planner';
import type { AnalysisPlanRead } from '@/lib/api/endpoints/experiment-analysis-plan';
import type { DesignCatalogUnit, Factor } from '@/lib/api/endpoints/experiment-design';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import { experimentEtag } from '@/lib/api/entity-tag';
import { isAccessRefusal, isAPIError } from '@/lib/api/errors';
import { problemCode } from '@/lib/api/problem';
import { getApiErrorMessage } from '@/lib/error-utils';
import { experimentKeys } from '@/lib/experiment-query-keys';
import { useCurrentUser } from '@/providers/auth-provider';
import { useAnalysisPlan } from '../hooks/use-analysis-plan';
import { useDesignCatalog, useDesignFactors } from '../hooks/use-design-pages';
import { factorUnitLabel } from '../lib/design-utils';
import {
  initialDraft,
  type PlannerDraft,
  plannerRequest,
  plannerResponseLabel,
  plannerTerms,
} from '../lib/planner-draft';
import { DesignUnavailable } from './design-controls';
import { PlannerFields } from './design-planner-fields';
import { PlannerResults } from './design-planner-results';
import { SizingAnnouncement, SizingResults } from './design-sizing-results';

type Props = { experiment: Experiment; active: boolean };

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
  consistent,
  factors,
  units,
  plan,
  refresh,
  onDenied,
}: {
  experiment: Experiment;
  consistent: boolean;
  factors: Factor[];
  units: DesignCatalogUnit[];
  plan: AnalysisPlanRead;
  refresh: () => void;
  onDenied: () => void;
}) {
  const [draft, setDraft] = useState(() => initialDraft(factors, plan));
  const responses = plan.response_options.filter((item) => !item.retired);
  const response = responses.find((item) => item.id === draft.response?.id) ?? responses[0];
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
    if (resetUnits || draft.term !== next.term) {
      next.change = '';
      next.halfWidth = '';
      next.margin = '';
      next.difference = '';
    }
    setDraft(next);
  }
  if (response !== draft.response) update({ response });
  const current = consistent
    ? { draft, etag: experimentEtag(experiment), context: experiment.context_revision }
    : null;
  const preview = useMatchingPreview(current, async (input, signal) => {
    const request = plannerRequest(input.draft, factors);
    if (typeof request === 'string') return { error: request };
    try {
      if ('goal' in request) {
        const { data, etag } = await sizeDesign(experiment.id, request, signal);
        return etag === input.etag ? { sizing: data } : { changed: true };
      }
      const { data, etag } = await previewDesign(experiment.id, request, signal);
      return etag === input.etag ? { data, request } : { changed: true };
    } catch (error) {
      if (isAccessRefusal(error)) return { denied: true };
      if (isAPIError(error) && problemCode(error.body) === 'invalid_design_proposal_request')
        return { error: 'Check the factor limits, increments and run budget.' };
      return { error: getApiErrorMessage(error) };
    }
  });
  const result = preview.result;
  if (result?.denied) return <DesignUnavailable onDenied={onDenied} />;
  if (result?.changed) return <RefreshDesign refresh={refresh} />;
  return (
    <section aria-label="Run planner" className="@container min-w-0 space-y-4 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-medium">Plan independent runs</h3>
        <div role="group" aria-label="Planning question" className="flex flex-wrap gap-2">
          {[false, true].map((sizing) => (
            <Button
              key={String(sizing)}
              type="button"
              size="sm"
              variant={draft.sizing === sizing ? 'default' : 'outline'}
              aria-pressed={draft.sizing === sizing}
              onClick={() => update({ sizing })}
            >
              {sizing ? 'How many runs?' : 'Compare a fixed count'}
            </Button>
          ))}
        </div>
      </div>
      <form
        className="min-w-0 space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          if (current && !preview.busy) void preview.run(current);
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
        <div className="flex justify-end border-t pt-3">
          {draft.sizing && <SizingAnnouncement sizing={result?.sizing} />}
          <Button type="submit" disabled={!consistent || preview.busy}>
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
          preview={result.data}
          request={result.request}
          responseLabel={plannerResponseLabel(response, draft.scale)}
          factors={factors}
          units={units}
        />
      )}
      {result?.sizing && (
        <SizingResults sizing={result.sizing} response={response} factors={factors} units={units} />
      )}
    </section>
  );
}

export default function DesignPlannerPanel({ experiment, active }: Props) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const [denied, setDenied] = useState(false);
  const definitions = useDesignFactors(experiment.id, 0, false, active);
  const catalog = useDesignCatalog(active);
  const plan = useAnalysisPlan(experiment.id, 0, active);
  const queries = [definitions, catalog, plan];
  function refresh() {
    void client.invalidateQueries({ queryKey: experimentKeys.detail(scopeKey, experiment.id) });
    void catalog.refetch();
  }
  if (denied || queries.some((query) => isAccessRefusal(query.error))) return <DesignUnavailable />;
  const error = queries.find((query) => query.error)?.error;
  if (error) return <LoadError error={error} onRetry={refresh} />;
  if (!definitions.data || !catalog.data || !plan.data || plan.isPlaceholderData)
    return <p role="status">Loading planner…</p>;
  const { factors, total } = definitions.data.data;
  if (
    !total ||
    total > 11 ||
    factors.length !== total ||
    factors.some(
      (factor) =>
        factor.retired_at || factor.kind !== 'numeric' || factor.active_version.kind !== 'numeric'
    )
  )
    return (
      <p role="status" className="text-sm">
        Initial designs require 1 to 11 active factors, all numeric. Review Factors to continue.
      </p>
    );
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
    factors.some(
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
      key={JSON.stringify([experiment.id, factors, labels, document?.effects_model])}
      experiment={experiment}
      consistent={
        definitions.data.etag === experimentEtag(experiment) &&
        plan.data.etag === definitions.data.etag
      }
      factors={factors}
      units={units}
      plan={plan.data.data}
      refresh={refresh}
      onDenied={() => setDenied(true)}
    />
  );
}
