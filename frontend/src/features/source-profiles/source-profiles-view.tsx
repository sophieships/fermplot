'use client';

import { Link } from '@tanstack/react-router';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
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
import { getApiErrorMessage } from '@/lib/error-utils';
import { formatTimestamp, timestampTitle } from '@/lib/format-timestamp';
import { useSourceProfilePages } from './hooks/use-source-profiles';

export default function SourceProfilesView() {
  const query = useSourceProfilePages();
  const profiles = query.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <PageContainer>
      <div className="flex flex-col gap-4">
        <PageHeader title="Source profiles" />
        {query.isError && (
          <Alert variant="error">
            <AlertDescription>{getApiErrorMessage(query.error)}</AlertDescription>
          </Alert>
        )}
        {query.isPending ? (
          <Skeleton className="h-40 w-full" />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead scope="col">Name</TableHead>
                <TableHead scope="col">Created by</TableHead>
                <TableHead scope="col">Created</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {profiles.map((profile) => (
                <TableRow key={profile.id}>
                  <TableCell className="space-x-2">
                    <Link
                      to="/data-library/source-profiles/$id"
                      params={{ id: profile.id }}
                      className="hover:underline focus-visible:underline"
                    >
                      {profile.name}
                    </Link>
                    {profile.retired_at && <Badge variant="outline">Retired</Badge>}
                  </TableCell>
                  <TableCell>{profile.created_by}</TableCell>
                  <TableCell title={timestampTitle(profile.created_at)}>
                    {formatTimestamp(profile.created_at)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        {query.isSuccess && profiles.length === 0 && (
          <p className="text-muted-foreground py-6 text-sm">No source profiles.</p>
        )}
        {query.hasNextPage && (
          <Button
            variant="outline"
            size="sm"
            className="self-start"
            disabled={query.isFetchingNextPage}
            onClick={() => void query.fetchNextPage()}
          >
            {query.isFetchingNextPage ? 'Loading…' : 'Load more'}
          </Button>
        )}
      </div>
    </PageContainer>
  );
}
