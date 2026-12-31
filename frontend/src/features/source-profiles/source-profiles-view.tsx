import { useInfiniteQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { EmptyState } from '@/components/empty-state';
import { LoadError } from '@/components/load-error';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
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
import { sourceProfilesAPI } from '@/lib/api/endpoints/source-profiles';
import { formatTimestamp, timestampTitle } from '@/lib/format-timestamp';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';

const PROFILE_PAGE = 25;

export default function SourceProfilesView() {
  const { principal, scopeKey, isSwitching } = useCurrentUser();
  const query = useInfiniteQuery({
    queryKey: ['source-profiles', scopeKey, 'pages'],
    enabled: !isSwitching,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      sourceProfilesAPI.list(
        { limit: PROFILE_PAGE, ...(pageParam ? { cursor: pageParam } : {}) },
        { signal }
      ),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  });
  const canUpload = permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician');
  const profiles = query.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <PageContainer>
      <div className="flex flex-col gap-4">
        <PageHeader title="Source profiles" />
        {query.isError && (
          <LoadError
            error={query.error}
            onRetry={() =>
              void (query.isFetchNextPageError ? query.fetchNextPage() : query.refetch())
            }
          />
        )}
        {query.isPending ? (
          <Skeleton className="h-40 w-full" />
        ) : query.isSuccess && profiles.length === 0 ? (
          <EmptyState
            title="No source profiles yet"
            description={
              canUpload
                ? 'Save a file layout for repeat uploads. Choose “Another layout, reviewed” when you upload a file.'
                : 'Source profiles store the column names and units for repeat uploads.'
            }
            action={
              canUpload && (
                <Button asChild>
                  <Link to="/upload">Upload an example file</Link>
                </Button>
              )
            }
          />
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
