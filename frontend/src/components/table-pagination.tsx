'use client';

import { IconChevronLeft, IconChevronRight } from '@tabler/icons-react';
import { Button } from '@/components/ui/button';

interface TablePaginationProps {
  offset: number;
  limit: number;
  total: number;
  onOffsetChange: (offset: number) => void;
  /** Accessible name for the nav landmark, e.g. "Run library pages" — more than one
   * paged table can share a screen. */
  label: string;
}

/**
 * Previous/next paging for a server-paged table.
 *
 * Offsets rather than page numbers, because that is what the list endpoints take; callers
 * that put the page in the URL convert at their own edge.
 */
export function TablePagination({
  offset,
  limit,
  total,
  onOffsetChange,
  label,
}: TablePaginationProps) {
  const page = Math.floor(offset / limit) + 1;
  const pageCount = Math.ceil(total / limit);
  // Nothing to say when the whole listing is on screen — but an offset past a listing
  // that has since shrunk still needs its way back.
  if (pageCount <= 1 && offset === 0) return null;

  const hasPrevious = offset > 0;
  const hasNext = offset + limit < total;

  return (
    <nav aria-label={label} className="flex items-center justify-between gap-3 border-t pt-3">
      <p className="text-sm text-muted-foreground">
        Page {page} of {pageCount}
      </p>
      <div className="flex gap-2">
        <Button
          variant="outline"
          size="sm"
          disabled={!hasPrevious}
          onClick={() => onOffsetChange(Math.max(0, offset - limit))}
        >
          <IconChevronLeft className="mr-1 h-4 w-4" />
          Previous
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={!hasNext}
          onClick={() => onOffsetChange(offset + limit)}
        >
          Next
          <IconChevronRight className="ml-1 h-4 w-4" />
        </Button>
      </div>
    </nav>
  );
}
