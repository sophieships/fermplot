'use client';

import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { formatTimestamp, timestampTitle } from '@/lib/format-timestamp';
import { useArtifactVersions } from '../hooks/use-artifacts';

export function ArtifactHistory({
  artifactId,
  active,
  headVersionId,
}: {
  artifactId: string;
  active: boolean;
  headVersionId: string | null;
}) {
  const query = useArtifactVersions(artifactId, active);
  if (query.isPending) return <Skeleton className="h-40 w-full" />;
  if (query.error) {
    return (
      <Alert variant="error">
        <AlertDescription>This artifact’s history could not be loaded.</AlertDescription>
      </Alert>
    );
  }
  const versions = query.data?.items ?? [];
  if (versions.length === 0) {
    return <p className="text-muted-foreground text-sm">This artifact has no versions yet.</p>;
  }
  const retitled = new Set(versions.map((version) => version.title)).size > 1;
  return (
    <div className="overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead scope="col">Version</TableHead>
            {retitled ? <TableHead scope="col">Title</TableHead> : null}
            <TableHead scope="col">Author</TableHead>
            <TableHead scope="col">Created</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {versions.map((version) => (
            <TableRow key={version.id}>
              <TableCell className="tabular-nums">
                v{version.version_number}
                {version.id === headVersionId ? (
                  <Badge variant="outline" className="ml-2">
                    Current
                  </Badge>
                ) : null}
              </TableCell>
              {retitled ? <TableCell>{version.title}</TableCell> : null}
              <TableCell>{version.author.actor_name}</TableCell>
              <TableCell className="whitespace-nowrap">
                <time dateTime={version.created_at} title={timestampTitle(version.created_at)}>
                  {formatTimestamp(version.created_at)}
                </time>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
