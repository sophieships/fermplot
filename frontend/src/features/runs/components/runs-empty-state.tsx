'use client';

import { IconDatabase, IconUpload } from '@tabler/icons-react';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { EmptyState } from '@/components/empty-state';
import { Button } from '@/components/ui/button';
import { formatShortcutKey, getIsMac } from '@/lib/keyboard-shortcuts';

interface RunsEmptyStateProps {
  hasFilters?: boolean;
  onClearFilters?: () => void;
}

/**
 * What the run list says when it has nothing to list.
 *
 * The two cases are different questions: filtered-to-nothing is a search problem, and the
 * only useful action is to undo the filters. An empty workspace is an onboarding problem,
 * and the only useful action is to bring data in. Neither one spells out the whole
 * first-run walkthrough any more -- those steps live in Help, which the same shortcut
 * opens, and an empty screen that hands the reader a numbered list has buried the one
 * thing they can do.
 */
export function RunsEmptyState({ hasFilters = false, onClearFilters }: RunsEmptyStateProps) {
  // Detected after mount, not from the shortcuts context: this renders inside RunsView,
  // which is also mounted outside the provider (its own tests do exactly that).
  const [isMac, setIsMac] = useState(false);
  useEffect(() => {
    setIsMac(getIsMac());
  }, []);

  if (hasFilters) {
    return (
      <EmptyState
        className="min-h-[50vh]"
        icon={IconDatabase}
        title="No runs match your filters"
        description="Try adjusting your filters or search query to find the runs you’re looking for."
        action={
          <Button onClick={onClearFilters} variant="outline">
            Clear filters
          </Button>
        }
      />
    );
  }

  return (
    <EmptyState
      className="min-h-[50vh]"
      icon={IconDatabase}
      title="No bioprocess runs yet"
      description="A run appears here as soon as you bring data in — every upload becomes one."
      action={
        <Button asChild>
          <Link href="/upload">
            <IconUpload className="h-4 w-4" />
            Upload a CSV
            <kbd className="pointer-events-none hidden select-none rounded border border-primary-foreground/30 px-1.5 font-mono text-[10px] font-medium sm:inline-flex">
              {formatShortcutKey('u', isMac)}
            </kbd>
          </Link>
        </Button>
      }
    />
  );
}
