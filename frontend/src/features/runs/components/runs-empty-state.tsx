'use client';

import { IconSearch, IconX } from '@tabler/icons-react';
import { Button } from '@/components/ui/button';

interface RunsNoMatchesProps {
  onClearFilters: () => void;
  /**
   * The nearest thing the workspace does hold, when the list can name one — "the closest
   * is 9.87 g/L, in fp-pen-820_basel_0996". Absent when nothing useful can be said, which
   * is better than a guess.
   */
  nearestMatch?: React.ReactNode;
}

/**
 * What the table's body says when the filters match nothing.
 *
 * Inside the table, not instead of it: the filters, the header and the column geometry
 * stay exactly where they were, so the reader can see which filter to loosen. Only the
 * body changes.
 */
export function RunsNoMatches({ onClearFilters, nearestMatch }: RunsNoMatchesProps) {
  return (
    <div
      data-testid="runs-no-matches"
      className="flex h-50 flex-col items-center justify-center gap-2.5 text-center"
    >
      <IconSearch aria-hidden="true" className="text-muted-foreground size-6" />
      <p className="text-sm">
        No runs match these filters.{' '}
        {nearestMatch ? <span className="text-muted-foreground">{nearestMatch}</span> : null}
      </p>
      <Button variant="secondary" size="sm" onClick={onClearFilters}>
        <IconX aria-hidden="true" className="size-4" />
        Clear filters
      </Button>
    </div>
  );
}
