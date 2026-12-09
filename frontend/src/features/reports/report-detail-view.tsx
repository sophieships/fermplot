'use client';

import { Link } from '@tanstack/react-router';
import { LoadError } from '@/components/load-error';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { isAPIError } from '@/lib/api/errors';
import { countLabel } from '@/lib/count-label';
import { formatTimestamp, formatTimestampIn } from '@/lib/format-timestamp';
import { DOCUMENT_GRID, documentItemClasses } from '@/lib/render/document-layout';
import { humanizeCode } from '@/lib/status';
import { cn } from '@/lib/utils';
import type { PublicationManifest } from '@/lib/validation/reports.schema';
import { FrozenItem } from './components/frozen-item';
import { SourceStatus } from './components/source-status';
import { useReport } from './hooks/use-reports';

export function FrozenEdition({ manifest }: { manifest: PublicationManifest }) {
  const classes = documentItemClasses(manifest.items.map((item) => item.layout));
  return (
    <article
      aria-label="Frozen edition"
      className={cn(DOCUMENT_GRID, 'gap-6 [overflow-wrap:anywhere]')}
    >
      {manifest.items.map((item, index) => (
        <div key={item.item_key} className={classes[index]}>
          <FrozenItem item={item} />
        </div>
      ))}
    </article>
  );
}

export default function ReportDetailView({ publicationId }: { publicationId: string }) {
  const query = useReport(publicationId);
  if (query.isPending)
    return (
      <PageContainer>
        <Skeleton className="h-64 w-full" />
      </PageContainer>
    );
  if (query.error || !query.data)
    return (
      <PageContainer>
        {isAPIError(query.error) && query.error.status === 404 ? (
          <div role="alert" className="space-y-3">
            <p>This report is not visible in this workspace.</p>
            <Button onClick={() => void query.refetch()}>Retry</Button>
          </div>
        ) : (
          <LoadError error={query.error} onRetry={() => void query.refetch()} />
        )}
      </PageContainer>
    );
  const { manifest, publication } = query.data.data;
  return (
    <PageContainer>
      <div className="mx-auto min-w-0 max-w-5xl space-y-6">
        <Link className="text-primary text-sm underline" to="/reports">
          Back to reports
        </Link>
        <PageHeader
          title={manifest.title}
          description={`Frozen edition ${manifest.edition} · ${manifest.items.length} items`}
        />
        <div className="space-y-3 text-sm">
          <p>
            Published by {manifest.publisher.actor_name} ·{' '}
            <time dateTime={manifest.published_at}>
              {formatTimestampIn(manifest.published_at, 'UTC')}
            </time>
          </p>
          <p>
            Board{' '}
            <Link
              className="text-primary underline"
              to="/boards/$id"
              params={{ id: manifest.board_id }}
            >
              {manifest.title}
            </Link>
          </p>
          <SourceStatus status={publication.source_status} />
        </div>
        {manifest.warnings.length ? (
          <ul aria-label="Edition warnings" className="list-disc pl-5">
            {manifest.warnings.map((warning, index) => (
              <li key={index}>{warning.message}</li>
            ))}
          </ul>
        ) : null}
        <FrozenEdition manifest={manifest} />
        <details className="border-t pt-4 text-sm">
          <summary className="cursor-pointer py-2 font-medium">Publication provenance</summary>
          <p>
            {publication.manifest_bytes} bytes · renderer {manifest.renderer_profile}
          </p>
          <p>
            Pinned {countLabel(manifest.evidence.runs.length, 'run')} ·{' '}
            {countLabel(manifest.evidence.experiments.length, 'experiment')} ·{' '}
            {countLabel(manifest.evidence.conditions.length, 'condition')} ·{' '}
            {countLabel(manifest.evidence.specs.length, 'response')} ·{' '}
            {countLabel(manifest.evidence.sources.length, 'source')}
          </p>
          {manifest.authors.length > 0 && (
            <p>Authored by {manifest.authors.map((author) => author.actor_name).join(', ')}</p>
          )}
          <ul aria-label="Acknowledgements" className="mt-2 space-y-1">
            {manifest.acknowledgements.map((acknowledgement) => (
              <li key={acknowledgement.subject}>
                {humanizeCode(acknowledgement.subject)} acknowledged by{' '}
                {acknowledgement.acknowledged_by.actor_name} ·{' '}
                {formatTimestamp(acknowledgement.acknowledged_at)}
              </li>
            ))}
          </ul>
        </details>
      </div>
    </PageContainer>
  );
}
