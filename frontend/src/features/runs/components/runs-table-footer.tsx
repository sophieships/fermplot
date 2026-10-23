'use client';

import { Button } from '@/components/ui/button';
import { formatCount } from '@/lib/format-number';

interface RunsTableFooterProps {
  rangeStart: number;
  rangeEnd: number;
  filteredTotal: number;
  workspaceTotal?: number;
  page: number;
  pageCount: number;
  onPageChange: (page: number) => void;
}

function Figure({ children }: { children: React.ReactNode }) {
  return <span className="font-mono tabular-nums">{children}</span>;
}

export function RunsTableFooter({
  rangeStart,
  rangeEnd,
  filteredTotal,
  workspaceTotal,
  page,
  pageCount,
  onPageChange,
}: RunsTableFooterProps) {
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
            of <Figure>{formatCount(filteredTotal)}</Figure>{' '}
            {filtered ? 'filtered runs' : 'runs'}
            {filtered ? (
              <>
                {' · '}
                <Figure>{formatCount(workspaceTotal)}</Figure> in the workspace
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
