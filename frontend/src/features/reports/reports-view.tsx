'use client';

import { Link } from '@tanstack/react-router';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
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
import { formatTimestampIn } from '@/lib/format-timestamp';
import { SourceStatus } from './components/source-status';
import { useReportPages } from './hooks/use-reports';

export default function ReportsView() {
  const query = useReportPages();
  const items = query.data?.pages.flatMap((page) => page.items) ?? [];
  return (
    <PageContainer>
      <div className="space-y-5">
        <PageHeader title="Reports" />
        {query.isPending ? <Skeleton className="h-64 w-full" /> : null}
        {query.error ? (
          <div role="alert" className="space-y-2">
            <p>Could not load reports.</p>
            <Button
              variant="outline"
              onClick={() =>
                void (query.isFetchNextPageError ? query.fetchNextPage() : query.refetch())
              }
            >
              Retry
            </Button>
          </div>
        ) : null}
        {!query.isPending && !query.error && items.length === 0 ? (
          <div className="space-y-3">
            <p>No report has been published in this workspace yet.</p>
            <p className="text-muted-foreground text-sm">Publish a document board to create one.</p>
            <Link className="text-primary underline" to="/boards">
              Open boards
            </Link>
          </div>
        ) : null}
        {items.length ? (
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead scope="col">Edition</TableHead>
                  <TableHead scope="col">Board</TableHead>
                  <TableHead scope="col">Publisher</TableHead>
                  <TableHead scope="col">Published (UTC)</TableHead>
                  <TableHead scope="col">Source status</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {items.map((item) => (
                  <TableRow key={item.id}>
                    <TableCell>
                      <Link
                        className="text-primary font-medium underline"
                        to="/reports/$publication_id"
                        params={{ publication_id: item.id }}
                      >
                        {item.title} · edition {item.edition_number}
                      </Link>
                    </TableCell>
                    <TableCell>
                      <Link
                        className="text-primary underline"
                        to="/boards/$id"
                        params={{ id: item.board_id }}
                      >
                        {item.title}
                      </Link>
                      <p className="text-muted-foreground text-xs">
                        Revision {item.board_revision}
                      </p>
                    </TableCell>
                    <TableCell>{item.publisher.actor_name}</TableCell>
                    <TableCell>
                      <time dateTime={item.published_at}>
                        {formatTimestampIn(item.published_at, 'UTC')}
                      </time>
                    </TableCell>
                    <TableCell>
                      <SourceStatus status={item.source_status} />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        ) : null}
        {query.hasNextPage ? (
          <Button
            variant="outline"
            disabled={query.isFetchingNextPage}
            onClick={() => void query.fetchNextPage()}
          >
            {query.isFetchingNextPage ? 'Loading…' : 'Load more reports'}
          </Button>
        ) : null}
      </div>
    </PageContainer>
  );
}
