import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useDebounce } from 'use-debounce';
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
import { runsAPI } from '@/lib/api/endpoints/runs';
import { getApiErrorMessage } from '@/lib/error-utils';
import { useCurrentUser } from '@/providers/auth-provider';

export function SourceDestination({
  choose,
  close,
}: {
  choose: (next: SourceChange) => void;
  close: () => void;
}) {
  const [name, setName] = useState('');
  const [search, setSearch] = useState('');
  const [query] = useDebounce(search.trim(), 250);
  const { scopeKey } = useCurrentUser();
  const runs = useQuery({
    queryKey: ['source-destinations', scopeKey, query],
    queryFn: ({ signal }) => runsAPI.list({ search: query || undefined, limit: 50 }, { signal }),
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
          <DialogTitle>Move file</DialogTitle>
          <DialogDescription className="sr-only">
            Choose a run to review the move.
          </DialogDescription>
        </DialogHeader>
        <Input
          aria-label="Search runs"
          placeholder="Search runs"
          type="search"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
        {runs.error && <div role="alert">{getApiErrorMessage(runs.error)}</div>}
        <div className="grid max-h-60 gap-1 overflow-auto">
          {runs.data?.runs.map((run) => (
            <Button
              key={run.id}
              variant="ghost"
              className="justify-start"
              onClick={() => choose({ action: 'move', destination_id: run.id })}
            >
              {run.name}
            </Button>
          ))}
        </div>
        <div className="flex gap-2">
          <Input
            aria-label="New run name"
            placeholder="New run name"
            value={name}
            maxLength={255}
            onChange={(event) => setName(event.target.value)}
          />
          <Button
            disabled={!name.trim()}
            onClick={() => choose({ action: 'move', new_run_name: name.trim() })}
          >
            Review new run
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
