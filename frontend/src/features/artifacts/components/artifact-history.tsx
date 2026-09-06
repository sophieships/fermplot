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
    return <p className="text-muted-foreground text-sm">This artifact has no definition yet.</p>;
  }
  return (
    <div className="overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead scope="col" className="text-right">
              Version
            </TableHead>
            <TableHead scope="col">Title</TableHead>
            <TableHead scope="col">Definition hash</TableHead>
            <TableHead scope="col">Author</TableHead>
            <TableHead scope="col">Created</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {versions.map((version) => (
            <TableRow key={version.id}>
              <TableCell className="text-right font-mono tabular-nums">
                {version.version_number}
                {version.id === headVersionId ? (
                  <Badge variant="outline" className="ml-2">
                    Head
                  </Badge>
                ) : null}
              </TableCell>
              <TableCell>{version.title}</TableCell>
              <TableCell className="font-mono text-xs break-all">
                {version.definition_hash}
              </TableCell>
              <TableCell>
                {version.author.actor_name}
                <span className="text-muted-foreground block text-xs">
                  {version.author.principal_type} · {version.author.credential_kind}
                </span>
              </TableCell>
              <TableCell className="text-xs">{version.created_at}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
