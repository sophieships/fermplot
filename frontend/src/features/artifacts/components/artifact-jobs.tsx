'use client';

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
import type { ArtifactRequestRead } from '@/lib/api/endpoints/artifacts';
import { humanizeCode, NEUTRAL, processStatusMeta } from '@/lib/status';
import { TerminalArtifactRequestStateSchema } from '@/lib/validation/artifacts.schema';
import { useArtifactCommand } from '../hooks/use-artifact-command';
import { isOpenRequest, type useArtifactRequests } from '../hooks/use-artifacts';

function requestStatusMeta(request: ArtifactRequestRead) {
  return isOpenRequest(request) ||
    TerminalArtifactRequestStateSchema.safeParse(request.state).success
    ? processStatusMeta(request.state)
    : { ...NEUTRAL, label: 'Unknown status' };
}

/**
 * Durable materialization requests. A reload during a background preparation rediscovers
 * the request here rather than leaving an untracked pending artifact behind.
 */
export function ArtifactJobs({
  artifactId,
  query,
  canCancel,
  onOpenMaterialization,
}: {
  artifactId: string;
  query: ReturnType<typeof useArtifactRequests>;
  canCancel: boolean;
  onOpenMaterialization: () => void;
}) {
  const command = useArtifactCommand(artifactId);

  if (query.isPending) return <Skeleton className="h-32 w-full" />;
  if (query.error) {
    return (
      <Alert variant="error">
        <AlertDescription>
          Background jobs could not be loaded. Any running job continues.
        </AlertDescription>
      </Alert>
    );
  }
  const requests = query.data?.items ?? [];
  if (requests.length === 0) {
    return <p className="text-muted-foreground text-sm">No background jobs.</p>;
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
                  <StatusMetaBadge meta={requestStatusMeta(request)} />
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
                  {isOpenRequest(request) ? (
                    canCancel ? (
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={command.busy || request.cancel_requested_at !== null}
                        onClick={() => void command.cancelRequest(request.id)}
                      >
                        Cancel
                      </Button>
                    ) : null
                  ) : request.materialization_id ? (
                    <Button variant="outline" size="sm" onClick={onOpenMaterialization}>
                      View results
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
