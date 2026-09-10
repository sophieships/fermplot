'use client';

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { useCurrentUser } from '@/providers/auth-provider';

export function ExperimentReferencePicker({
  kind,
  value,
  label,
  excludeId,
  onChange,
}: {
  kind: 'owner' | 'predecessor' | 'program' | 'destination';
  value: string | null;
  label: string;
  excludeId?: string;
  onChange: (id: string | null, label: string) => void;
}) {
  const { scopeKey } = useCurrentUser();
  const [search, setSearch] = useState('');
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState(false);
  const query = useQuery({
    queryKey: ['experiment-reference', scopeKey, kind, search, offset],
    enabled: open,
    queryFn: async ({ signal }) => {
      if (kind === 'program') {
        const page = await experimentsAPI.facets(search, offset, { signal });
        return {
          total: page.total,
          options: page.programs.map((program) => ({
            id: program,
            label: program,
            secondary: '',
          })),
        };
      }
      if (kind === 'owner') {
        const page = await experimentsAPI.owners(search, offset, { signal });
        return {
          total: page.total,
          options: page.owners.map((owner) => ({
            id: owner.membership_id,
            label: owner.display_name,
            secondary: owner.email,
          })),
        };
      }
      const page = await experimentsAPI.list(
        { search: search.trim() || undefined, limit: 20, offset },
        { signal }
      );
      return {
        total: page.total,
        options: page.experiments
          .filter((item) => item.id !== excludeId)
          .map((item) => ({
            id: item.id,
            label: item.name,
            secondary: item.status,
            disabled: kind === 'destination' && !['planned', 'active'].includes(item.status),
          })),
      };
    },
    retry: false,
  });
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        {kind !== 'program' && (
          <span className="text-sm break-words">{value ? label : 'Not assigned'}</span>
        )}
        <Button
          type="button"
          variant="outline"
          size="sm"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          {open ? 'Close search' : `Choose ${kind}`}
        </Button>
        {value && (
          <Button type="button" variant="ghost" size="sm" onClick={() => onChange(null, '')}>
            Clear {kind}
          </Button>
        )}
      </div>
      {open && (
        <div className="bg-card space-y-2 rounded-md border p-3">
          <Input
            aria-label={`Search ${kind === 'owner' ? 'workspace members' : kind === 'program' ? 'existing programs' : kind === 'destination' ? 'destination experiments' : 'predecessor experiments'}`}
            type="search"
            maxLength={kind === 'program' ? 120 : 255}
            value={search}
            onChange={(event) => {
              setSearch(event.target.value);
              setOffset(0);
            }}
          />
          {query.isPending && (
            <p role="status" className="text-muted-foreground text-xs">
              Searching…
            </p>
          )}
          {query.error ? (
            <div role="alert" className="text-sm">
              Could not load choices.{' '}
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void query.refetch()}
              >
                Retry
              </Button>
            </div>
          ) : (
            query.data && (
              <>
                <ul className="max-h-48 space-y-1 overflow-y-auto">
                  {query.data.options.map((option) => (
                    <li key={option.id}>
                      <button
                        type="button"
                        disabled={Boolean('disabled' in option && option.disabled)}
                        className="disabled:opacity-50 hover:bg-accent focus-visible:ring-ring w-full rounded p-2 text-left text-sm focus-visible:ring-2"
                        onClick={() => {
                          onChange(option.id, option.label);
                          setOpen(false);
                        }}
                      >
                        <span className="block break-words">{option.label}</span>
                        <span className="text-muted-foreground text-xs">{option.secondary}</span>
                      </button>
                    </li>
                  ))}
                </ul>
                {!query.data.options.length && (
                  <p className="text-muted-foreground text-sm">No matches on this page.</p>
                )}
                <div className="flex items-center justify-between gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={!offset}
                    onClick={() => setOffset(offset - 20)}
                  >
                    Previous
                  </Button>
                  <span className="text-muted-foreground text-xs">Page {offset / 20 + 1}</span>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={offset + 20 >= query.data.total}
                    onClick={() => setOffset(offset + 20)}
                  >
                    Next
                  </Button>
                </div>
              </>
            )
          )}
        </div>
      )}
    </div>
  );
}
