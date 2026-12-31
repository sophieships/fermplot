import { useInfiniteQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import type { SourceChange } from '@/lib/api/endpoints/data-sources';
import { sourceProfilesAPI } from '@/lib/api/endpoints/source-profiles';
import { getApiErrorMessage } from '@/lib/error-utils';
import { useCurrentUser } from '@/providers/auth-provider';

export function SourceLayout({
  choose,
  close,
}: {
  choose: (next: SourceChange) => void;
  close: () => void;
}) {
  const [zone, setZone] = useState('');
  const [layout, setLayout] = useState('');
  const { scopeKey } = useCurrentUser();
  const profiles = useInfiniteQuery({
    queryKey: ['source-layouts', scopeKey],
    initialPageParam: null as string | null,
    queryFn: ({ signal, pageParam }) =>
      sourceProfilesAPI.list({ limit: 50, cursor: pageParam ?? undefined }, { signal }),
    getNextPageParam: (page) => page.next_cursor,
  });
  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next) close();
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Read again</DialogTitle>
          <DialogDescription className="sr-only">
            Choose a saved layout or change the file time zone.
          </DialogDescription>
        </DialogHeader>
        <label>
          Approved layout
          <select
            className="mt-1 block w-full rounded-md border bg-background p-2"
            value={layout}
            onChange={(event) => setLayout(event.target.value)}
          >
            <option value="">Keep current layout</option>
            {profiles.data?.pages
              .flatMap((page) => page.items)
              .map(
                (item) =>
                  item.latest_approved_revision_id &&
                  !item.retired_at && (
                    <option key={item.id} value={item.latest_approved_revision_id}>
                      {item.name}
                    </option>
                  )
              )}
          </select>
        </label>
        {profiles.hasNextPage && (
          <Button variant="outline" onClick={() => void profiles.fetchNextPage()}>
            More layouts
          </Button>
        )}
        {profiles.error && <div role="alert">{getApiErrorMessage(profiles.error)}</div>}
        <label>
          File time zone
          <Input
            value={zone}
            placeholder="Keep current time zone"
            onChange={(event) => setZone(event.target.value)}
            list="source-zones"
          />
          <datalist id="source-zones">
            <option value="UTC" />
            {Intl.supportedValuesOf('timeZone').map((name) => (
              <option key={name} value={name} />
            ))}
          </datalist>
        </label>
        <Button
          disabled={!zone.trim() && !layout}
          onClick={() =>
            choose({
              action: 'reread',
              profile_revision_id: layout || null,
              timezone: zone.trim() || null,
            })
          }
        >
          Review readings
        </Button>
      </DialogContent>
    </Dialog>
  );
}
