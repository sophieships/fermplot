'use client';

import { Button } from '@/components/ui/button';

interface RunsTableFooterProps {
  /** 1-based index of the first row on screen, or 0 when there are none. */
  rangeStart: number;
  rangeEnd: number;
  /** How many runs match the current filters, across every page. */
  filteredTotal: number;
  /** How many runs the workspace holds, unfiltered. Omitted when it is not yet known. */
  workspaceTotal?: number;
  page: number;
  pageCount: number;
  onPageChange: (page: number) => void;
}

/** Figures set in mono, so two of them in one sentence line up rather than drift. */
function Figure({ children }: { children: React.ReactNode }) {
  return <span className="font-mono tabular-nums">{children}</span>;
}

/**
 * The table card's own footer: what is on screen, out of what, and the way to the rest.
 *
 * Inside the card rather than under it, because the sentence describes the rows above it —
 * and because a control that sits outside the card scrolled off the bottom of the window
 * whenever the filter bar grew.
 */
export function RunsTableFooter({
  rangeStart,
  rangeEnd,
  filteredTotal,
  workspaceTotal,
  page,
  pageCount,
  onPageChange,
}: RunsTableFooterProps) {
  // Only said when it differs: "137 filtered runs · 137 in the workspace" is a fact stated
  // twice, and a reader who has applied no filter is not asking about a subset.
  const filtered = workspaceTotal !== undefined && workspaceTotal !== filteredTotal;

  return (
    <>
      <p className="text-muted-foreground text-xs">
        {filteredTotal === 0 ? (
          'No matching runs'
        ) : (
          <>
            Showing{' '}
            <Figure>
              {rangeStart}–{rangeEnd}
            </Figure>{' '}
            of <Figure>{filteredTotal.toLocaleString('en-GB')}</Figure>{' '}
            {filtered ? 'filtered runs' : 'runs'}
            {filtered ? (
              <>
                {' · '}
                <Figure>{workspaceTotal.toLocaleString('en-GB')}</Figure> in the workspace
              </>
            ) : null}
          </>
        )}
      </p>
      <span className="flex-1" />
      <nav aria-label="Run library pages" className="flex items-center gap-2.5">
        <p className="text-muted-foreground text-xs">
          Page <Figure>{page}</Figure> of <Figure>{Math.max(pageCount, 1)}</Figure>
        </p>
        <Button
          variant="secondary"
          size="sm"
          className="h-7"
          disabled={page <= 1}
          onClick={() => onPageChange(page - 1)}
        >
          Previous
        </Button>
        <Button
          variant="secondary"
          size="sm"
          className="h-7"
          disabled={page >= pageCount}
          onClick={() => onPageChange(page + 1)}
        >
          Next
        </Button>
      </nav>
    </>
  );
}
