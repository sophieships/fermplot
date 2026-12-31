import { useInfiniteQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { type StagedSourceFile, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { formatTimestamp } from '@/lib/format-timestamp';
import { useCurrentUser } from '@/providers/auth-provider';
import { FileResult } from './experiment-drop';

type Arrival = NonNullable<StagedSourceFile['inbox']>;

export function PreviousImport({ reading }: { reading: Arrival }) {
  const { previous, same_file: copy } = reading;
  if (copy)
    return (
      <Link className="block underline" to="/runs/$id" params={{ id: copy.run_id }}>
        {copy.status === 'processing' ? 'Import in progress' : 'Already imported'} · View run
      </Link>
    );
  if (!previous) return null;
  return (
    <Link className="block underline" to="/runs/$id" params={{ id: previous.run_id }}>
      Version {previous.version} {previous.processing ? 'import in progress' : 'already imported'}
    </Link>
  );
}

export function FolderInbox({ onReview }: { onReview: (file: StagedSourceFile) => void }) {
  const [open, setOpen] = useState(false);
  const [versions, setVersions] = useState<string>();
  const { scopeKey } = useCurrentUser();
  const listing = useInfiniteQuery({
    queryKey: ['folder-inbox', scopeKey, versions],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      sourceFilesAPI.list(
        { inbox: true, inbox_path: versions, limit: 25, cursor: pageParam },
        { signal }
      ),
    getNextPageParam: (page) => page.next_cursor,
    enabled: open,
  });
  return (
    <section className="mt-4">
      <Button type="button" variant="outline" aria-expanded={open} onClick={() => setOpen(!open)}>
        Inbox
      </Button>
      {open && (
        <>
          <Button
            type="button"
            variant="ghost"
            disabled={listing.isFetching}
            onClick={() => void listing.refetch()}
          >
            {listing.isFetching ? 'Checking…' : 'Refresh'}
          </Button>
          {versions && (
            <Button type="button" variant="ghost" onClick={() => setVersions(undefined)}>
              All files
            </Button>
          )}
          {listing.isError && (
            <LoadError error={listing.error} onRetry={() => void listing.refetch()} />
          )}
          {listing.data?.pages[0].items.length === 0 && <p role="status">No files waiting.</p>}
          <ul className="divide-y">
            {listing.data?.pages
              .flatMap((page) => page.items)
              .map((file) => {
                const reading = file.inbox;
                if (!reading) return null;
                const path = reading.folder + ' / ' + file.original_name;
                return (
                  <FileResult
                    key={file.id}
                    path={path}
                    read={{
                      id: file.id,
                      digest: file.sha256,
                      duplicate: reading.same_file?.run_id,
                      processing: reading.same_file?.status === 'processing',
                      kind: reading.reader ?? reading.file_kind ?? undefined,
                      layout: reading.layout ?? undefined,
                      suggestion: reading.suggestion ?? undefined,
                    }}
                    detail={
                      <div className="text-muted-foreground">
                        <span className="font-medium text-foreground">
                          Version {reading.version}
                        </span>
                        {!reading.same_file && <PreviousImport reading={reading} />}
                        {!versions && (
                          <Button
                            type="button"
                            variant="link"
                            size="sm"
                            aria-label={'Versions of ' + path}
                            onClick={() => setVersions(reading.path_id)}
                          >
                            View versions
                          </Button>
                        )}
                        <div>
                          {formatTimestamp(file.created_at, file.created_at)} · Expires{' '}
                          {formatTimestamp(file.expires_at, file.expires_at)}
                          {file.duplicate === 'staged' ? ' · Duplicate file' : ''}
                        </div>
                      </div>
                    }
                  >
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      aria-label={`Review ${path}, version ${reading.version}`}
                      onClick={() => onReview(file)}
                    >
                      Review
                    </Button>
                  </FileResult>
                );
              })}
          </ul>
          {listing.hasNextPage && (
            <Button
              type="button"
              variant="outline"
              disabled={listing.isFetching}
              onClick={() => void listing.fetchNextPage()}
            >
              Older files
            </Button>
          )}
        </>
      )}
    </section>
  );
}
