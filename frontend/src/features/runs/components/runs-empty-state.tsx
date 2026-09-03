'use client';

import { IconSearch, IconX } from '@tabler/icons-react';
import { Button } from '@/components/ui/button';

interface RunsNoMatchesProps {
  onClearFilters: () => void;
  nearestMatch?: React.ReactNode;
}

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
