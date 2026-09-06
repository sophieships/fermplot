'use client';

import { useRouter } from 'next/navigation';
import { useMemo, useState } from 'react';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge, StatusMetaBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { isAPIError } from '@/lib/api/errors';
import { PANEL_CHART_HEIGHT_PX } from '@/components/charts/metric-panel-option';
import { useChartTheme } from '@/lib/chart-theme';
import {
  DEFAULT_RENDER_TIME_ZONE,
  type EvidenceRenderOptions,
} from '@/lib/render/artifact-rendering';
import { renderStoredPayload } from '@/lib/render/render-artifact';
import { RENDERER_PROFILE } from '@/lib/validation/artifacts.schema';
import { ArtifactEvidence } from './components/artifact-evidence';
import { ArtifactHistory } from './components/artifact-history';
import { ArtifactJobs } from './components/artifact-jobs';
import { ArtifactVersionDialog } from './components/artifact-version-dialog';
import { freshnessBadges, KIND_LABELS } from './lib/artifact-display';
import { useArtifact } from './hooks/use-artifacts';
import { useArtifactCommand } from './hooks/use-artifact-command';
import { useReviewedRevision } from './hooks/use-reviewed-revision';

const DETAIL_RENDER: EvidenceRenderOptions = {
  width: 880,
  height: PANEL_CHART_HEIGHT_PX,
  locale: 'en-US',
  timeZone: DEFAULT_RENDER_TIME_ZONE,
  profile: RENDERER_PROFILE,
};

export default function ArtifactDetailView({ artifactId }: { artifactId: string }) {
  const router = useRouter();
  const theme = useChartTheme();
  const query = useArtifact(artifactId);
  const command = useArtifactCommand(artifactId);
  const [tab, setTab] = useState('evidence');

  const detail = query.data?.data;
  const revision = useReviewedRevision(query.data?.etag ?? null);
  const etag = revision.etag;
  const materialization = detail?.head_materialization ?? null;

  // A command the reader ran themselves moves the revision; the next read is adopted
  // without a second review, because they are looking at its receipt.
  const run = async (send: () => Promise<unknown>) => {
    if (await send()) revision.review();
  };

  const rendered = useMemo(() => {
    if (!materialization || !detail) return null;
    return renderStoredPayload(
      materialization.payload,
      detail.artifact.title,
      { ...DETAIL_RENDER, theme },
      materialization.renderer_profile
    );
  }, [detail, materialization, theme]);

  if (query.isPending) {
    return (
      <PageContainer>
        <Skeleton className="h-64 w-full" />
      </PageContainer>
    );
  }

  if (query.error || !detail) {
    const missing = isAPIError(query.error) && query.error.status === 404;
    return (
      <PageContainer>
        <Alert variant="error">
          <AlertDescription>
            {missing
              ? 'This artifact is not visible in this workspace.'
              : 'This artifact could not be loaded.'}
          </AlertDescription>
        </Alert>
      </PageContainer>
    );
  }

  const artifact = detail.artifact;
  const archived = artifact.state === 'archived';

  return (
    <PageContainer>
      <div className="space-y-5">
        <PageHeader
          title={artifact.title}
          description={`${KIND_LABELS[artifact.kind]} · revision ${artifact.record_revision} · ${artifact.version_count} version${artifact.version_count === 1 ? '' : 's'}`}
          actions={
            <div className="flex flex-wrap gap-2">
              <ArtifactVersionDialog
                artifactId={artifactId}
                kind={artifact.kind}
                liveEtag={query.data?.etag ?? null}
                disabled={archived}
                spec={detail.head_version?.spec ?? null}
              />
              <Button
                variant="outline"
                disabled={archived || etag === null || revision.diverged || command.busy}
                onClick={() => etag && void run(() => command.refresh(artifactId, 'inline', etag))}
              >
                Refresh
              </Button>
              <Button
                variant="outline"
                disabled={archived || etag === null || revision.diverged || command.busy}
                onClick={() => etag && void run(() => command.archive(artifactId, etag))}
              >
                Archive
              </Button>
            </div>
          }
        >
          <div className="mt-2 flex flex-wrap gap-1">
            {archived ? <Badge variant="outline">Archived</Badge> : null}
            {artifact.freshness ? (
              freshnessBadges(artifact.freshness).map((badge) => (
                <StatusMetaBadge key={badge.meta.label} meta={badge.meta} title={badge.title} />
              ))
            ) : (
              <Badge variant="outline">No evidence yet</Badge>
            )}
          </div>
        </PageHeader>

        {revision.diverged ? (
          <Alert variant="warning">
            <AlertDescription className="flex flex-wrap items-center gap-3">
              <span className="flex-1">
                This artifact changed while it was open: revision {artifact.record_revision} is
                now on screen, and no command will be sent against the revision you read.
                Review what is shown, then continue.
              </span>
              <Button variant="outline" size="sm" onClick={revision.review}>
                Review and continue
              </Button>
            </AlertDescription>
          </Alert>
        ) : null}

        {command.error ? (
          <Alert variant="error">
            <AlertDescription className="flex flex-wrap items-center gap-3">
              <span className="flex-1">{command.error}</span>
              <Button variant="outline" size="sm" onClick={() => void query.refetch()}>
                Reload
              </Button>
            </AlertDescription>
          </Alert>
        ) : null}

        {command.receipt ? (
          <Alert variant="success">
            <AlertDescription>
              Committed as receipt {command.receipt.receipt_id} ({command.receipt.operation}).
            </AlertDescription>
          </Alert>
        ) : null}

        <Tabs value={tab} onValueChange={setTab}>
          <TabsList>
            <TabsTrigger value="evidence">Evidence</TabsTrigger>
            <TabsTrigger value="history">History</TabsTrigger>
            <TabsTrigger value="jobs">Preparation</TabsTrigger>
          </TabsList>

          <TabsContent value="evidence" className="pt-4">
            {materialization === null ? (
              <Alert variant="warning">
                <AlertDescription>
                  This artifact has no saved evidence yet. A background preparation may still be
                  running; the Preparation tab lists every request.
                </AlertDescription>
              </Alert>
            ) : rendered?.supported ? (
              <div className="space-y-4">
                <ArtifactEvidence rendering={rendered.rendering} render={DETAIL_RENDER} />
                <section aria-label="Materialization identity">
                  <h3 className="text-muted-foreground mb-1 text-xs">Materialization</h3>
                  <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
                    <div>
                      <dt className="text-muted-foreground text-xs">Payload hash</dt>
                      <dd className="break-all">{materialization.payload_hash}</dd>
                    </div>
                    <div>
                      <dt className="text-muted-foreground text-xs">Input vector hash</dt>
                      <dd className="break-all">{materialization.input_vector_hash}</dd>
                    </div>
                    <div>
                      <dt className="text-muted-foreground text-xs">Renderer</dt>
                      <dd>
                        {materialization.renderer_profile} / {materialization.renderer_build}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-muted-foreground text-xs">Captured</dt>
                      <dd>{materialization.captured_at}</dd>
                    </div>
                    <div className="sm:col-span-2">
                      <dt className="text-muted-foreground text-xs">Dependency edges</dt>
                      <dd className="break-all">
                        {materialization.input_manifest.dependencies
                          .map((edge) => edge.edge_kind)
                          .join(', ') || 'none recorded'}
                      </dd>
                    </div>
                  </dl>
                </section>
                {materialization.warnings.length > 0 ? (
                  <Alert variant="warning">
                    <AlertDescription>
                      <p className="font-medium">Capture warnings</p>
                      <ul className="mt-1 list-disc pl-5">
                        {materialization.warnings.map((warning, index) => (
                          <li key={`warning:${index}`} className="break-all">
                            {JSON.stringify(warning)}
                          </li>
                        ))}
                      </ul>
                    </AlertDescription>
                  </Alert>
                ) : null}
              </div>
            ) : (
              <Alert variant="error">
                <AlertDescription>
                  {rendered?.supported === false
                    ? rendered.reason
                    : 'This payload cannot be rendered by this build.'}{' '}
                  It is retained exactly as saved; payload hash {materialization.payload_hash}.
                </AlertDescription>
              </Alert>
            )}
          </TabsContent>

          <TabsContent value="history" className="pt-4">
            <ArtifactHistory
              artifactId={artifactId}
              active={tab === 'history'}
              headVersionId={artifact.head_version_id}
            />
          </TabsContent>

          <TabsContent value="jobs" className="pt-4">
            <ArtifactJobs
              artifactId={artifactId}
              active={tab === 'jobs'}
              onOpenMaterialization={() => {
                setTab('evidence');
                void query.refetch();
              }}
            />
          </TabsContent>
        </Tabs>

        <Button variant="ghost" size="sm" onClick={() => router.push('/artifacts')}>
          Back to artifacts
        </Button>
      </div>
    </PageContainer>
  );
}
