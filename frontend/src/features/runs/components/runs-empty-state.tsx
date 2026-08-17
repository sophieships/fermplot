'use client';

import { IconDatabase, IconUpload } from '@tabler/icons-react';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { formatShortcutKey, getIsMac } from '@/lib/keyboard-shortcuts';
import { ONBOARDING_STEPS } from '@/lib/onboarding';

interface RunsEmptyStateProps {
  hasFilters?: boolean;
  onClearFilters?: () => void;
}

export function RunsEmptyState({ hasFilters = false, onClearFilters }: RunsEmptyStateProps) {
  // Detected after mount, not from the shortcuts context: this renders inside RunsView,
  // which is also mounted outside the provider (its own tests do exactly that).
  const [isMac, setIsMac] = useState(false);
  useEffect(() => {
    setIsMac(getIsMac());
  }, []);

  if (hasFilters) {
    return (
      <div className="flex flex-col items-center justify-center py-16 px-4 text-center min-h-[50vh]">
        <IconDatabase className="h-12 w-12 text-muted-foreground mb-4" />
        <h3 className="text-lg font-semibold mb-2">No runs match your filters</h3>
        <p className="text-muted-foreground mb-4 max-w-md">
          Try adjusting your filters or search query to find the runs you&apos;re looking for.
        </p>
        <Button onClick={onClearFilters} variant="outline">
          Clear filters
        </Button>
      </div>
    );
  }

  return (
    <div className="flex flex-col items-center justify-center py-16 px-4 text-center min-h-[50vh]">
      <IconDatabase className="h-12 w-12 text-muted-foreground mb-4" />
      <h3 className="text-lg font-semibold mb-2">No bioprocess runs yet</h3>
      <p className="text-muted-foreground mb-6 max-w-md">
        A run appears here as soon as you bring data in. The path to your first plot:
      </p>
      <ol className="mb-6 max-w-md space-y-3 text-left">
        {ONBOARDING_STEPS.map((step, index) => (
          <li key={step} className="flex items-start gap-3">
            <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-medium text-muted-foreground">
              {index + 1}
            </span>
            <span className="text-sm text-muted-foreground">{step}</span>
          </li>
        ))}
      </ol>
      <div className="flex flex-wrap items-center justify-center gap-3">
        <Button asChild>
          <Link href="/upload">
            <IconUpload className="h-4 w-4" />
            Upload a CSV
            <kbd className="pointer-events-none hidden select-none rounded border border-primary-foreground/30 px-1.5 font-mono text-[10px] font-medium sm:inline-flex">
              {formatShortcutKey('u', isMac)}
            </kbd>
          </Link>
        </Button>
        <Button asChild variant="outline">
          <Link href="/analytics/compare">See a sample layout</Link>
        </Button>
      </div>
    </div>
  );
}
