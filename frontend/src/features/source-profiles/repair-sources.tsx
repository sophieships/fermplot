'use client';

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useRef, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { runKeys } from '@/features/runs';
import { uploadRefusal } from '@/features/upload';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { dataSourcesAPI } from '@/lib/api/endpoints/data-sources';
import type { IngestionAcceptedResponse } from '@/lib/api/endpoints/ingestions';
import { type PinnedSource, sourceProfilesAPI } from '@/lib/api/endpoints/source-profiles';
import { RATE_LIMIT_RETRY } from '@/lib/api/rate-limit-retry';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';

const PAGE_SIZE = 100;
const refusal = uploadRefusal('applyChannelRules', {
  ingestion_already_active: 'This data source already has ingestion work in progress.',
  channel_rules_ignore_every_channel: 'These rules would leave the source with no readings.',
  channel_rules_revision_not_newer: 'This source already uses these rules or a newer revision.',
});

export default function RepairSources({
  profileId,
  staleRevisionId,
  approvedRevisionId,
  onReview,
}: {
  profileId: string;
  staleRevisionId: string;
  approvedRevisionId: string;
  onReview?: () => void;
}) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const sending = useRef(false);
  const [busy, setBusy] = useState(false);
  const [outcomes, setOutcomes] = useState<ReadonlyMap<string, string | null>>(new Map());
  const command = useReceiptCommand<IngestionAcceptedResponse>({ invalidate: [], refusal });
  const sources = useQuery({
    queryKey: [
      'source-profile-pinned-sources',
      scopeKey,
      profileId,
      staleRevisionId,
      approvedRevisionId,
    ],
    queryFn: async ({ signal }) => {
      const rows = new Map<string, PinnedSource>();
      for (let offset = 0; ; offset += PAGE_SIZE) {
        const page = await sourceProfilesAPI.listPinnedSources(
          profileId,
          staleRevisionId,
          { limit: PAGE_SIZE, offset },
          { signal }
        );
        for (const source of page.data_sources) rows.set(source.id, source);
        if (offset + PAGE_SIZE >= page.total) return [...rows.values()];
      }
    },
    // Applying rules removes the source from the server's list. Keep the batch and its answers together.
    staleTime: 'static',
    retry: retryUnlessRefused,
  });
  const pending = sources.data?.filter((source) => outcomes.get(source.id) !== null) ?? [];

  async function reprocess() {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    function record(id: string, error: string | null) {
      setOutcomes((current) => new Map(current).set(id, error));
    }
    try {
      for (const source of pending) {
        if (!command.isMounted()) break;
        const receipt = await command.run(
          commandSignature('data_source.channel_rules.apply', [source.id, approvedRevisionId]),
          (key) =>
            dataSourcesAPI.applyChannelRules(source.id, approvedRevisionId, key, {
              retry: RATE_LIMIT_RETRY,
            }),
          { target: source.id, onFailure: (error) => record(source.id, error) }
        );
        if (receipt && command.isMounted()) record(source.id, null);
        void client.invalidateQueries({
          queryKey: runKeys.dataSourcesAll(scopeKey, source.run_id),
        });
        void client.invalidateQueries({ queryKey: runKeys.ingestions(scopeKey, source.run_id) });
      }
    } finally {
      sending.current = false;
      if (command.isMounted()) setBusy(false);
      void client.invalidateQueries({ queryKey: ['source-profiles', scopeKey, profileId] });
    }
  }

  return (
    <section className="space-y-4" aria-labelledby="repair-sources-heading">
      <h2 id="repair-sources-heading" className="text-lg font-medium">
        Sources
      </h2>
      {sources.isError ? (
        <LoadError error={sources.error} onRetry={() => void sources.refetch()} />
      ) : sources.isPending ? (
        <Skeleton className="h-24" />
      ) : sources.data.length === 0 ? (
        <p className="text-sm text-muted-foreground">No sources are pinned to this revision.</p>
      ) : (
        <>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>File</TableHead>
                <TableHead>Run</TableHead>
                <TableHead>Status</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {sources.data.map((source) => (
                <TableRow key={source.id}>
                  <TableCell>{source.filename ?? '—'}</TableCell>
                  <TableCell>
                    <Link
                      to="/runs/$id"
                      params={{ id: source.run_id }}
                      search={{ tab: 'mappings' }}
                      hash={`data-source-${source.id}`}
                      className="underline underline-offset-4"
                    >
                      {source.run_name}
                    </Link>
                  </TableCell>
                  <TableCell aria-live="polite" className="whitespace-normal">
                    {outcomes.get(source.id) === null ? 'Queued' : outcomes.get(source.id)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          {(pending.length > 0 || busy) && (
            <Button disabled={busy} onClick={() => void reprocess()}>
              {busy
                ? 'Reprocessing…'
                : `Reprocess ${pending.length} ${pending.length === 1 ? 'source' : 'sources'}`}
            </Button>
          )}
        </>
      )}
      {onReview && (
        <Button variant="outline" disabled={busy} onClick={onReview}>
          Review again
        </Button>
      )}
    </section>
  );
}
