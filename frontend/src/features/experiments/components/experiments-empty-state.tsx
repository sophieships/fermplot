'use client';

import { IconFlask, IconSearch, IconX } from '@tabler/icons-react';
import Link from 'next/link';
import { EmptyState } from '@/components/empty-state';
import { Button } from '@/components/ui/button';

export function ExperimentsOnboarding() {
  return (
    <EmptyState
      className="bg-card rounded-lg border border-dashed"
      icon={IconFlask}
      title="No experiments yet"
      description="An experiment groups the runs of one study so they can be planned, browsed and compared together. This workspace has none."
      action={
        <Button variant="secondary" asChild>
          <Link href="/runs">Go to Runs</Link>
        </Button>
      }
      data-testid="experiments-onboarding"
    />
  );
}

export function ExperimentsNoMatches({ onClearFilters }: { onClearFilters: () => void }) {
  return (
    <div
      data-testid="experiments-no-matches"
      className="flex h-50 flex-col items-center justify-center gap-2.5 text-center"
    >
      <IconSearch aria-hidden="true" className="text-muted-foreground size-6" />
      <p className="text-sm">No experiments match these filters.</p>
      <Button variant="secondary" size="sm" onClick={onClearFilters}>
        <IconX aria-hidden="true" className="size-4" />
        Clear filters
      </Button>
    </div>
  );
}
