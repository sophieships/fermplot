'use client';

import { useEffect, useRef } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { StatusMetaBadge } from '@/components/ui/badge';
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
import { humanizeCode } from '@/lib/status';
import { useArtifactCommand } from '../hooks/use-artifact-command';
import { requestStateMeta } from '../lib/artifact-display';
import { OPEN_REQUEST_STATES, useArtifactRequests } from '../hooks/use-artifacts';

/**
 * Durable materialization requests. A reload during a background preparation rediscovers
 * the request here rather than leaving an untracked pending artifact behind.
 */
export function ArtifactJobs({
  artifactId,
  active,
  onOpenMaterialization,
  onSettled,
}: {
  artifactId: string;
  active: boolean;
  onOpenMaterialization: () => void;
  /** A publication advances the head version, materialization and title together. */
  onSettled: () => void;
}) {
  const query = useArtifactRequests(artifactId, active);
  const command = useArtifactCommand(artifactId);
  const open = (query.data?.items ?? []).some((item) => OPEN_REQUEST_STATES.includes(item.state));
  const wasOpen = useRef(false);

  useEffect(() => {
    if (wasOpen.current && !open) onSettled();
    wasOpen.current = open;
  }, [onSettled, open]);

  if (query.isPending) return <Skeleton className="h-32 w-full" />;
  if (query.error) {
    return (
      <Alert variant="error">
        <AlertDescription>
          The preparation requests could not be loaded. Any running preparation continues.
        </AlertDescription>
      </Alert>
    );
  }
  const requests = query.data?.items ?? [];
  if (requests.length === 0) {
    return (
      <p className="text-muted-foreground text-sm">
        No background preparation has been requested for this artifact.
      </p>
    );
  }
  return (
    <div className="space-y-3">
      {command.error ? (
        <Alert variant="error">
          <AlertDescription>{command.error}</AlertDescription>
        </Alert>
      ) : null}
      <div className="overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead scope="col">Request</TableHead>
              <TableHead scope="col">State</TableHead>
              <TableHead scope="col" className="text-right">
                Attempts
              </TableHead>
              <TableHead scope="col">Outcome</TableHead>
              <TableHead scope="col">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {requests.map((request) => (
              <TableRow key={request.id}>
                <TableCell className="text-xs break-all">
                  {request.id}
                  <span className="text-muted-foreground block">
                    target version {request.target_version_id}
                  </span>
                </TableCell>
                <TableCell>
                  <StatusMetaBadge meta={requestStateMeta(request.state)} />
                  {request.cancel_requested_at ? (
                    <span className="text-muted-foreground block text-xs">
                      cancellation requested
                    </span>
                  ) : null}
                </TableCell>
                <TableCell className="text-right font-mono tabular-nums">
                  {request.attempt_count}
                </TableCell>
                <TableCell className="text-xs break-all">
                  {request.failure_code
                    ? humanizeCode(request.failure_code)
                    : request.materialization_id
                      ? `materialization ${request.materialization_id}`
                      : 'no output yet'}
                </TableCell>
                <TableCell>
                  {OPEN_REQUEST_STATES.includes(request.state) ? (
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={command.busy || request.cancel_requested_at !== null}
                      onClick={() => void command.cancelRequest(request.id)}
                    >
                      Cancel
                    </Button>
                  ) : request.materialization_id ? (
                    <Button variant="outline" size="sm" onClick={onOpenMaterialization}>
                      View evidence
                    </Button>
                  ) : null}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}
