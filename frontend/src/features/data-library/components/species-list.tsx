'use client';

import { IconFlask, IconSearch } from '@tabler/icons-react';
import { useState } from 'react';
import { toast } from 'sonner';
import { EmptyState } from '@/components/empty-state';
import { TablePagination } from '@/components/table-pagination';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import type { Species } from '@/lib/api/endpoints/species';
import { getApiErrorMessage } from '@/lib/error-utils';
import { SPECIES_PAGE_SIZE, useSpecies } from '../hooks/use-species';

function formulaKindLabel(kind: Species['formula_kind']): string | null {
  switch (kind) {
    case 'empirical':
      return 'per C';
    case 'molecular':
    case null:
      return null;
    default:
      return 'Unknown formula kind';
  }
}

function SpeciesTable({ rows }: { rows: Species[] }): React.ReactElement {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Code</TableHead>
          <TableHead>Name</TableHead>
          <TableHead>Formula</TableHead>
          <TableHead className="text-right">Charge</TableHead>
          <TableHead className="text-right">Ash fraction</TableHead>
          <TableHead className="text-right">Molar mass (g/mol)</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((row) => {
          const formulaLabel = formulaKindLabel(row.formula_kind);
          return (
            <TableRow key={row.code}>
              <TableCell className="font-mono">{row.code}</TableCell>
              <TableCell>{row.name}</TableCell>
              <TableCell className="font-mono">
                {row.formula ?? '—'}
                {formulaLabel && (
                  <span className="ml-2 font-sans text-xs text-muted-foreground">
                    {formulaLabel}
                  </span>
                )}
              </TableCell>
              <TableCell className="text-right tabular-nums">{row.charge}</TableCell>
              <TableCell className="text-right tabular-nums">
                {row.ash_fraction == null ? '—' : row.ash_fraction.toFixed(4)}
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {row.molar_mass == null ? '—' : row.molar_mass.toFixed(3)}
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}

export function SpeciesList(): React.ReactElement {
  const [searchInput, setSearchInput] = useState('');
  const { species, total, offset, setOffset, search, setSearch, isLoading, isError, refetch } =
    useSpecies();

  let body: React.ReactNode;
  if (isError) {
    body = (
      <EmptyState
        icon={IconFlask}
        title="Failed to load species"
        action={
          <Button
            onClick={() => {
              refetch().catch((failure: unknown) => toast.error(getApiErrorMessage(failure)));
            }}
          >
            Try again
          </Button>
        }
      />
    );
  } else if (isLoading) {
    body = <Skeleton className="h-64 w-full" />;
  } else if (species.length === 0) {
    body = (
      <EmptyState
        icon={IconFlask}
        title={search ? `No species match "${search}"` : 'No species yet'}
      />
    );
  } else {
    body = (
      <div className="space-y-3">
        <SpeciesTable rows={species} />
        <TablePagination
          offset={offset}
          limit={SPECIES_PAGE_SIZE}
          total={total}
          onOffsetChange={setOffset}
          label="Species pages"
        />
      </div>
    );
  }

  return (
    <section className="flex min-h-0 flex-1 flex-col gap-4 overflow-auto rounded-lg border bg-card p-4">
      <h2 className="text-lg font-semibold">Species</h2>
      <div className="relative max-w-sm">
        <IconSearch className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
        <Input
          type="text"
          aria-label="Search species"
          placeholder="Search species..."
          value={searchInput}
          onChange={(e) => {
            setSearchInput(e.target.value);
            setSearch(e.target.value);
          }}
          className="pl-9"
        />
      </div>
      {body}
    </section>
  );
}
