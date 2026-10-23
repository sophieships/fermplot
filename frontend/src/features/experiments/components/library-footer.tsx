'use client';

import { Button } from '@/components/ui/button';
import { formatCount } from '@/lib/format-number';

interface LibraryFooterProps {
  rangeStart: number;
  rangeEnd: number;
  total: number;
  noun: string;
  emptyLabel: string;
  page: number;
  pageCount: number;
  pagesLabel: string;
  onPageChange: (page: number) => void;
}

function Figure({ children }: { children: React.ReactNode }) {
  return <span className="font-mono tabular-nums">{children}</span>;
}

export function LibraryFooter({
  rangeStart,
  rangeEnd,
  total,
  noun,
  emptyLabel,
  page,
  pageCount,
  pagesLabel,
  onPageChange,
}: LibraryFooterProps) {
  return (
    <div className="flex w-full min-w-0 flex-col gap-2 py-2 sm:flex-row sm:items-center sm:py-0">
      <p className="text-muted-foreground text-xs">
        {total === 0 ? (
          emptyLabel
        ) : (
          <>
            Showing{' '}
            <Figure>
              {rangeStart}–{rangeEnd}
            </Figure>{' '}
            of <Figure>{formatCount(total)}</Figure> {noun}
          </>
        )}
      </p>
      <span className="hidden flex-1 sm:block" />
      <nav aria-label={pagesLabel} className="flex w-full shrink-0 items-center gap-2.5 sm:w-auto">
        <p className="text-muted-foreground mr-auto text-xs whitespace-nowrap">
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
    </div>
  );
}
