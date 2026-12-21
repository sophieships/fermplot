import { skipToken, useQuery } from '@tanstack/react-query';
import { LoadError } from '@/components/load-error';
import { SaveEvidenceDialog } from '@/features/boards/index';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import { studyResultsAPI } from '@/lib/api/endpoints/study-results';
import { isAccessRefusal } from '@/lib/api/errors';
import { formatTimestamp } from '@/lib/format-timestamp';
import { humanizeCode } from '@/lib/status';
import { TITLE_MAX } from '@/lib/validation/artifacts.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { useCompletionSnapshot, useCompletionSnapshots } from '../hooks/use-completion-snapshots';
import { useStudyEffects } from '../hooks/use-study-results';
import { DesignUnavailable } from './design-controls';
import { EffectsView } from './results-effects';
import { EffectsPredict } from './results-effects-predict';

function LoadingEffects() {
  return (
    <p role="status" className="text-muted-foreground text-sm">
      Loading effects…
    </p>
  );
}

function CompletedEffects({ experimentId }: { experimentId: string }) {
  const snapshots = useCompletionSnapshots(experimentId, 0);
  const latest = snapshots.data?.snapshots[0];
  const snapshot = useCompletionSnapshot(experimentId, latest?.id, 0);
  const error = snapshots.error ?? snapshot.error;
  if (isAccessRefusal(error)) return <DesignUnavailable />;
  if (error) {
    return (
      <LoadError
        error={error}
        onRetry={() => void (snapshots.error ? snapshots : snapshot).refetch()}
      />
    );
  }
  if (snapshots.isPending || (latest && snapshot.isPending)) return <LoadingEffects />;
  const detail = snapshot.data;
  if (!latest || detail?.response_manifest.schema_version !== 3) {
    return <p className="text-muted-foreground text-sm">No Effects capture for this completion.</p>;
  }
  const { response_manifest: manifest, effects_captures: captures } = detail;
  return (
    <section className="space-y-4">
      <h3 className="text-sm font-medium">
        Effects at completion ·{' '}
        <time dateTime={latest.created_at}>{formatTimestamp(latest.created_at)}</time>
      </h3>
      {manifest.effects
        .filter((item) => item.refusal)
        .map(({ response_id, refusal }) => (
          <p className="text-sm" key={response_id}>
            {manifest.matrix.responses.find(({ id }) => id === response_id)?.label} ·{' '}
            {humanizeCode(refusal ?? '')}
          </p>
        ))}
      {(captures.length > 0 || manifest.effects.length === 0) && (
        <EffectsView effects={{ responses: captures.map(({ response }) => response) }} />
      )}
    </section>
  );
}

export default function StudyEffectsPanel({
  experiment,
  captureId,
}: {
  experiment: Experiment;
  captureId?: string;
}) {
  const { scopeKey } = useCurrentUser();
  const completed = experiment.status === 'completed';
  const live = useStudyEffects(experiment, !completed && !captureId);
  const captured = useQuery({
    queryKey: ['experiment', scopeKey, experiment.id, 'effects-capture', captureId],
    queryFn: captureId
      ? ({ signal }) => studyResultsAPI.effectsCapture(experiment.id, captureId, { signal })
      : skipToken,
    retry: false,
  });
  if (!captureId && completed) return <CompletedEffects experimentId={experiment.id} />;

  const query = captureId ? captured : live;
  if (isAccessRefusal(query.error)) return <DesignUnavailable />;
  if (query.error) return <LoadError error={query.error} onRetry={() => void query.refetch()} />;
  if (captureId && captured.data) {
    return (
      <section className="space-y-4">
        <h3 className="text-sm font-medium">
          Effects from analysis plan revision {captured.data.response.analysis_plan_revision}
        </h3>
        <EffectsView effects={{ responses: [captured.data.response] }} />
      </section>
    );
  }
  const effects = live.data;
  return !captureId && effects ? (
    <EffectsView
      effects={effects}
      responseSettings={(response) =>
        response.fit && !('kind' in response.fit) && !response.fit.whole_plot_error ? (
          <EffectsPredict
            key={JSON.stringify([
              response.response_id,
              effects.equipment?.[response.response_id]?.inputs_digest,
              effects.responses.map((item) => [item.response_id, item.inputs_digest]),
            ])}
            effects={effects}
            response={response}
            fit={response.fit}
          />
        ) : null
      }
      responseAction={(response) =>
        response.outcome !== 'withheld' && (
          <SaveEvidenceDialog
            disabled={live.isFetching}
            build={() => ({
              draft: {
                kind: 'effects:v1',
                title: `Effects · ${response.label}`.slice(0, TITLE_MAX),
                experimentId: experiment.id,
                responseId: response.response_id,
              },
              summary: null,
              refusals: [],
            })}
          />
        )
      }
    />
  ) : (
    <LoadingEffects />
  );
}
