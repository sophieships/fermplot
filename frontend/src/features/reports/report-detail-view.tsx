'use client';

import Link from 'next/link';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { isAPIError } from '@/lib/api/errors';
import { countLabel } from '@/lib/count-label';
import { formatTimestamp } from '@/lib/format-timestamp';
import { humanizeCode } from '@/lib/status';
import type { PublicationManifest } from '@/lib/validation/reports.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { FrozenItem } from './components/frozen-item';
import { ReportExport } from './components/report-export';
import { SourceStatus } from './components/source-status';
import { useReport } from './hooks/use-reports';

export function FrozenEdition({ manifest }: { manifest: PublicationManifest }) {
  return (
    <article
      aria-label="Frozen edition"
      className="grid min-w-0 grid-cols-1 gap-6 [overflow-wrap:anywhere] md:grid-cols-2"
    >
      {manifest.items.map((item) => (
        <div
          key={item.item_key}
          className={item.layout.width === 'full' ? 'min-w-0 md:col-span-2' : 'min-w-0'}
        >
          <FrozenItem item={item} />
        </div>
      ))}
    </article>
  );
}

export default function ReportDetailView({ publicationId }: { publicationId: string }) {
  const query = useReport(publicationId);
  const { scopeKey } = useCurrentUser();
  if (query.isPending)
    return (
      <PageContainer>
        <Skeleton className="h-64 w-full" />
      </PageContainer>
    );
  if (query.error || !query.data)
    return (
      <PageContainer>
        <div role="alert" className="space-y-3">
          <p>
            {isAPIError(query.error) && query.error.status === 404
              ? 'This report is not visible in this workspace.'
              : 'This frozen edition could not be loaded.'}
          </p>
          <Button onClick={() => void query.refetch()}>Retry</Button>
        </div>
      </PageContainer>
    );
  const { manifest, publication } = query.data.data;
  return (
    <PageContainer>
      <div className="mx-auto min-w-0 max-w-5xl space-y-6">
        <Link className="text-primary text-sm underline" href="/reports">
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
              {new Date(manifest.published_at).toLocaleString('en-US', { timeZone: 'UTC' })} UTC
            </time>
          </p>
          <p className="break-all">
            <Link className="text-primary underline" href={`/boards/${manifest.board_id}`}>
              Board {manifest.board_id}
            </Link>{' '}
            · revision {manifest.board_revision}
          </p>
          <SourceStatus status={publication.source_status} />
        </div>
        <ReportExport
          key={`${scopeKey}:${publicationId}`}
          publicationId={publicationId}
          etag={query.data.etag}
        />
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
          <p className="break-all">Manifest SHA-256 {publication.manifest_hash}</p>
          <p>
            {publication.manifest_bytes} bytes · renderer {manifest.renderer_profile}
          </p>
          <p>
            Catalogue epoch {manifest.evidence.catalogue_epoch} · fingerprint{' '}
            <span className="break-all">{manifest.evidence.catalog_fingerprint}</span>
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
