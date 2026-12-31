import { useInfiniteQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { readAsLabel } from '@/features/upload';
import { type StagedSourceFile, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { formatTimestamp } from '@/lib/format-timestamp';
import { useCurrentUser } from '@/providers/auth-provider';
import type { DropItem } from '../lib/drop';

type Arrival = NonNullable<StagedSourceFile['inbox']>;

export function PreviousImport({ reading }: { reading: Arrival }) {
  const { previous, same_file: copy } = reading;
  if (copy)
    return (
      <Link className="block underline" to="/runs/$id" params={{ id: copy.run_id }}>
        Duplicate of {copy.name} ·{' '}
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

export function FolderInbox({ onReview }: { onReview: (items: DropItem[]) => void }) {
  const [open, setOpen] = useState(false);
  const [versions, setVersions] = useState<string>();
  const [chosen, setChosen] = useState(new Set<string>());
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
    gcTime: 0,
  });
  const files = listing.data?.pages.flatMap((page) => page.items) ?? [];
  const selected = files.filter((file) => chosen.has(file.id));
  function review(rows: StagedSourceFile[]) {
    onReview(
      rows.map((staged) => ({
        path: staged.inbox?.folder + '/' + staged.original_name,
        file: { name: staged.original_name, staged },
      }))
    );
  }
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
          {selected.length > 0 && (
            <Button type="button" onClick={() => review(selected)}>
              Review selected ({selected.length})
            </Button>
          )}
          <ul className="divide-y">
            {files.map((file) => {
              const reading = file.inbox;
              if (!reading) return null;
              const path = reading.folder + ' / ' + file.original_name;
              const kind = reading.reader ?? reading.file_kind;
              const label = path + ', version ' + reading.version;
              return (
                <li key={file.id} className="flex items-start justify-between gap-2 py-3 text-sm">
                  <div className="min-w-0 [overflow-wrap:anywhere]">
                    <label className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={chosen.has(file.id)}
                        aria-label={'Select ' + label}
                        onChange={() => {
                          const next = new Set(chosen);
                          if (!next.delete(file.id)) next.add(file.id);
                          setChosen(next);
                        }}
                      />
                      <strong>{path}</strong>
                      <span>Version {reading.version}</span>
                    </label>
                    <PreviousImport reading={reading} />
                    <div>
                      {reading.layout ??
                        (kind ? 'Header suggests ' + readAsLabel(kind) : 'Unknown layout')}
                    </div>
                    <div className="text-muted-foreground">
                      {formatTimestamp(file.created_at, file.created_at)} · Expires{' '}
                      {formatTimestamp(file.expires_at, file.expires_at)}
                    </div>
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
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    aria-label={'Review ' + label}
                    onClick={() => review([file])}
                  >
                    Review
                  </Button>
                </li>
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
