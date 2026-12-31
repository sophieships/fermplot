import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { z } from 'zod';
import { usePublishBreadcrumbTitle } from '@/components/breadcrumb-title-provider';
import { LoadError } from '@/components/load-error';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge, StatusMetaBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { useAnalysisChoices } from '@/hooks/use-analysis-choices';
import type { ArtifactMaterializationRead } from '@/lib/api/endpoints/artifacts';
import { isAccessRefusal, isAPIError } from '@/lib/api/errors';
import { useChartTheme } from '@/lib/chart-theme';
import { countLabel } from '@/lib/count-label';
import { dynamic } from '@/lib/dynamic';
import { formatTimestamp, timestampTitle } from '@/lib/format-timestamp';
import {
  DEFAULT_RENDER_TIME_ZONE,
  EVIDENCE_CHART_HEIGHT_PX,
  type EvidenceRenderOptions,
} from '@/lib/render/artifact-rendering';
import { renderStoredPayload } from '@/lib/render/render-artifact';
import { humanizeCode } from '@/lib/status';
import * as storage from '@/lib/storage';
import { toast } from '@/lib/toast';
import {
  ArtifactSpecSchema,
  AuthoredKindNameSchema,
  RENDERER_PROFILE,
} from '@/lib/validation/artifacts.schema';
import { CountSchema, UuidSchema } from '@/lib/validation/common.schema';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';
import { ArtifactEvidence } from './components/artifact-evidence';
import { ArtifactHistory } from './components/artifact-history';
import { ArtifactJobs } from './components/artifact-jobs';
import { ArtifactVersionDialog } from './components/artifact-version-dialog';
import { type ArtifactCommandReceipt, useArtifactCommand } from './hooks/use-artifact-command';
import { isOpenRequest, useArtifact, useArtifactRequests } from './hooks/use-artifacts';
import { useReviewedRevision } from './hooks/use-reviewed-revision';
import { freshnessBadges, KIND_LABELS, NOT_PREPARED_LABEL } from './lib/artifact-display';

const CheckResult = dynamic(
  () => import('@/features/experiments/index').then(({ CheckResult }) => CheckResult),
  {
    loading: () => <Skeleton className="h-8 w-36" />,
  }
);

const PlannedSelection = z.object({ condition_kind: z.literal('planned') });

const DETAIL_RENDER: EvidenceRenderOptions = {
  width: 880,
  height: EVIDENCE_CHART_HEIGHT_PX,
  locale: 'en-US',
  timeZone: DEFAULT_RENDER_TIME_ZONE,
  profile: RENDERER_PROFILE,
};

/** One saved materialization: what this build renders of it, and the identity it carries. */
function SavedEvidence({
  materialization,
  title,
}: {
  materialization: ArtifactMaterializationRead;
  title: string;
}) {
  const theme = useChartTheme();
  const choiceEvidence = materialization.choice_evidence;
  const { data: register } = useAnalysisChoices(!!choiceEvidence?.choices.length);
  const rendered = useMemo(
    () =>
      renderStoredPayload(
        materialization.payload,
        title,
        { ...DETAIL_RENDER, theme },
        materialization.renderer_build
      ),
    [materialization, theme, title]
  );

  if (!rendered.supported) {
    return (
      <Alert variant="error">
        <AlertDescription>{rendered.reason} It is retained exactly as saved.</AlertDescription>
      </Alert>
    );
  }

  return (
    <div className="space-y-4">
      {materialization.input_manifest.selection.cohort_complete === true &&
        (materialization.payload.kind === 'effects:v1' ||
          (materialization.payload.kind === 'kpi:v1' &&
            Array.isArray(materialization.payload.treatments) &&
            PlannedSelection.safeParse(materialization.input_manifest.selection.selection)
              .success)) && <CheckResult key={materialization.id} saved={materialization} />}
      <ArtifactEvidence
        rendering={rendered.rendering}
        render={DETAIL_RENDER}
        choiceEvidence={choiceEvidence}
        register={register}
      />
      <p className="text-muted-foreground text-xs">
        Captured{' '}
        <time
          dateTime={materialization.captured_at}
          title={timestampTitle(materialization.captured_at)}
        >
          {formatTimestamp(materialization.captured_at)}
        </time>
      </p>
      {materialization.warnings.length > 0 ? (
        <Alert variant="warning">
          <AlertDescription>
            <p className="font-medium">Capture warnings</p>
            <ul className="mt-1 list-disc pl-5">
              {materialization.warnings.map((warning, index) => (
                <li key={`${warning.code}:${index}`}>
                  {humanizeCode(warning.code)}: {warning.message}
                </li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      ) : null}
    </div>
  );
}

const QueuedCommandSchema = z.object({
  id: UuidSchema,
  reservedRevision: CountSchema.optional(),
  publicationRevision: CountSchema,
});

export default function ArtifactDetailView({ artifactId }: { artifactId: string }) {
  const { principal, scopeKey } = useCurrentUser();
  const canEdit = permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician');
  const query = useArtifact(artifactId);
  const requests = useArtifactRequests(artifactId, true);
  const [tab, setTab] = useState('results');
  const queuedKey = storage.signedInStorageKey(scopeKey, `artifact.${artifactId}.queued-command`);
  const [queuedCommand, setQueuedCommandState] = useState(
    () => QueuedCommandSchema.safeParse(storage.readSessionJson(queuedKey)).data ?? null
  );
  const [inlineVersionRevision, setInlineVersionRevision] = useState<string | null>(null);

  const { refetch: reload } = query;
  const refetch = useCallback(() => {
    void reload();
  }, [reload]);

  const unavailable =
    isAccessRefusal(query.error) || (isAPIError(query.error) && query.error.status === 410);
  const [refused, setRefused] = useState(false);
  if (unavailable && !refused) setRefused(true);
  if (query.isSuccess && refused) setRefused(false);
  const detail = unavailable || refused ? undefined : query.data?.data;
  const materialization = detail?.head_materialization ?? null;
  const jobs = requests.data?.items ?? [];
  const hasJobs = jobs.length > 0;
  const jobsOpen = jobs.some(isOpenRequest);
  const preparationReasonId = useId();
  const queuedRequest = jobs.find((job) => job.id === queuedCommand?.id);
  const publishedRequest = queuedRequest?.state === 'succeeded' ? queuedRequest : undefined;
  const publishedRequestId = publishedRequest?.id;
  const liveArtifact = detail?.artifact;
  const command = useArtifactCommand(artifactId, ({ result }) => {
    if (result.kind === 'artifact_request' && liveArtifact) {
      setQueuedCommand({ id: result.id, publicationRevision: liveArtifact.record_revision + 1 });
    }
  });
  const ownsLiveRevision =
    liveArtifact !== undefined &&
    (String(liveArtifact.record_revision) === inlineVersionRevision ||
      liveArtifact.record_revision === queuedCommand?.reservedRevision ||
      (liveArtifact.record_revision === queuedCommand?.publicationRevision &&
        publishedRequest?.materialization_id != null &&
        liveArtifact.head_materialization_id === publishedRequest.materialization_id));
  const revision = useReviewedRevision(query.data?.etag ?? null, ownsLiveRevision);
  const etag = revision.etag;
  const jobsWereOpen = useRef(false);
  const lastPublishedRequest = useRef<string | undefined>(undefined);

  useEffect(() => {
    const requestJustPublished =
      publishedRequestId !== undefined && publishedRequestId !== lastPublishedRequest.current;
    if (requestJustPublished || (jobsWereOpen.current && !jobsOpen)) refetch();
    lastPublishedRequest.current = publishedRequestId;
    jobsWereOpen.current = jobsOpen;
    if (queuedRequest && !isOpenRequest(queuedRequest)) storage.removeSession(queuedKey);
  }, [refetch, jobsOpen, publishedRequestId, queuedRequest, queuedKey]);
  usePublishBreadcrumbTitle(detail?.artifact.title);

  if (query.isPending) {
    return (
      <PageContainer>
        <Skeleton className="h-64 w-full" />
      </PageContainer>
    );
  }

  if (!detail) {
    return (
      <PageContainer>
        {isAPIError(query.error) && query.error.status === 404 ? (
          <Alert variant="error">
            <AlertDescription>This artifact is not visible in this workspace.</AlertDescription>
          </Alert>
        ) : (
          <LoadError error={query.error} onRetry={refetch} />
        )}
      </PageContainer>
    );
  }

  const artifact = detail.artifact;
  const archived = artifact.state === 'archived';
  const authored = AuthoredKindNameSchema.safeParse(artifact.kind);
  const spec = ArtifactSpecSchema.safeParse(detail.head_version?.spec);
  const definition = spec.success
    ? { kind: spec.data.kind, spec: spec.data }
    : authored.success && !detail.head_version
      ? { kind: authored.data, spec: null }
      : null;
  const readOnly = artifact.state !== 'active';

  function setQueuedCommand(queued: z.infer<typeof QueuedCommandSchema>) {
    storage.writeSessionJson(queuedKey, queued);
    setQueuedCommandState(queued);
  }

  const run = async (send: () => ReturnType<typeof command.refresh>, done: string) => {
    const receipt = await send();
    if (!receipt) return;
    if (receipt.result.kind === 'artifact_request') {
      toast.success('Data update queued');
      return;
    }
    revision.review();
    toast.success(done);
  };

  const reviewVersionReceipt = ({ result }: ArtifactCommandReceipt) => {
    if (result.kind === 'artifact') {
      setInlineVersionRevision(result.record_revision);
    } else if (result.kind === 'artifact_request') {
      const reservedRevision = artifact.record_revision + 1;
      setQueuedCommand({
        id: result.id,
        reservedRevision,
        publicationRevision: reservedRevision + 1,
      });
    }
  };

  return (
    <PageContainer>
      <div className="space-y-5">
        <PageHeader
          title={artifact.title}
          description={`${Object.hasOwn(KIND_LABELS, artifact.kind) ? KIND_LABELS[artifact.kind] : 'Unknown artifact kind'} · ${countLabel(artifact.version_count, 'version')}`}
          actions={
            canEdit ? (
              <div className="flex flex-wrap gap-2">
                {definition && (
                  <ArtifactVersionDialog
                    artifactId={artifactId}
                    {...definition}
                    liveEtag={query.data?.etag ?? null}
                    disabled={readOnly || jobsOpen || command.busy}
                    disabledReasonId={jobsOpen ? preparationReasonId : undefined}
                    onReceipt={reviewVersionReceipt}
                  />
                )}
                <Button
                  variant={artifact.freshness?.data_state === 'stale' ? 'default' : 'outline'}
                  aria-describedby={jobsOpen ? preparationReasonId : undefined}
                  disabled={
                    readOnly || jobsOpen || etag === null || revision.diverged || command.busy
                  }
                  onClick={() =>
                    etag && void run(() => command.refresh(artifactId, etag), 'Data updated')
                  }
                >
                  Update data
                </Button>
                <Button
                  variant="outline"
                  disabled={readOnly || etag === null || revision.diverged || command.busy}
                  onClick={() =>
                    etag && void run(() => command.archive(artifactId, etag), 'Artifact archived')
                  }
                >
                  Archive
                </Button>
                {jobsOpen ? (
                  <div className="basis-full">
                    <h2 className="sr-only">Artifact preparation</h2>
                    {/* eslint-disable-next-line fermplot/no-helper-text -- Explains why New version and Update data are disabled. */}
                    <p
                      id={preparationReasonId}
                      className="text-muted-foreground text-sm"
                      role="status"
                    >
                      Waiting for the queued preparation.
                    </p>
                  </div>
                ) : null}
              </div>
            ) : undefined
          }
        >
          <div className="mt-2 flex flex-wrap gap-1">
            {readOnly && (
              <Badge variant="outline">{archived ? 'Archived' : 'Unknown status'}</Badge>
            )}
            {artifact.freshness ? (
              freshnessBadges(artifact.freshness).map((badge) => (
                <StatusMetaBadge key={badge.meta.label} meta={badge.meta} title={badge.title} />
              ))
            ) : (
              <Badge variant="outline">{NOT_PREPARED_LABEL}</Badge>
            )}
          </div>
        </PageHeader>

        {query.error ? <LoadError error={query.error} onRetry={refetch} /> : null}

        {revision.diverged ? (
          <Alert variant="warning">
            <AlertDescription layout="row">
              <span className="flex-1">
                This artifact changed while it was open: revision {artifact.record_revision} is now
                on screen, and no command will be sent against the revision you read. Review what is
                shown, then continue.
              </span>
              <Button variant="outline" size="sm" onClick={revision.review}>
                Review and continue
              </Button>
            </AlertDescription>
          </Alert>
        ) : null}

        {command.error ? (
          <Alert variant="error">
            <AlertDescription layout="row">
              <span className="flex-1">{command.error}</span>
              <Button variant="outline" size="sm" onClick={() => void query.refetch()}>
                Reload
              </Button>
            </AlertDescription>
          </Alert>
        ) : null}

        <Tabs value={tab} onValueChange={setTab}>
          <TabsList>
            <TabsTrigger value="results">Results</TabsTrigger>
            <TabsTrigger value="history">History</TabsTrigger>
            {hasJobs ? <TabsTrigger value="jobs">Jobs</TabsTrigger> : null}
          </TabsList>

          <TabsContent value="results" className="mt-4">
            {materialization === null ? (
              <Alert variant="warning">
                <AlertDescription>
                  {hasJobs
                    ? 'This artifact has no results yet. A background job may still be running.'
                    : 'This artifact has no results yet.'}
                </AlertDescription>
              </Alert>
            ) : (
              <SavedEvidence materialization={materialization} title={artifact.title} />
            )}
          </TabsContent>

          <TabsContent value="history" className="mt-4">
            <ArtifactHistory
              artifactId={artifactId}
              active={tab === 'history'}
              headVersionId={artifact.head_version_id}
            />
          </TabsContent>

          {hasJobs ? (
            <TabsContent value="jobs" className="mt-4">
              <ArtifactJobs
                artifactId={artifactId}
                query={requests}
                canCancel={canEdit}
                onOpenMaterialization={() => {
                  setTab('results');
                  void refetch();
                }}
              />
            </TabsContent>
          ) : null}
        </Tabs>
      </div>
    </PageContainer>
  );
}
