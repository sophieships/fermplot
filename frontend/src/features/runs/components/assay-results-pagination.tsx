import { Button } from '@/components/ui/button';

interface AssayResultsPaginationProps {
  page: number;
  pageCount: number;
  pageSize: number;
  loaded: number;
  total: number;
  onPageChange: (page: number) => void;
}

export function AssayResultsPagination({
  page,
  pageCount,
  pageSize,
  loaded,
  total,
  onPageChange,
}: AssayResultsPaginationProps) {
  const first = (page - 1) * pageSize + 1;
  const last = Math.min(page * pageSize, loaded);
  return (
    <div className="flex flex-col gap-2 text-sm text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
      <p aria-live="polite">
        Showing {first}&ndash;{last} of {loaded} loaded results ({total} total)
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => onPageChange(page - 1)}
          disabled={page === 1}
        >
          Previous
        </Button>
        <span>
          Page {page} of {pageCount}
        </span>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => onPageChange(page + 1)}
          disabled={page === pageCount}
        >
          Next
        </Button>
      </div>
    </div>
  );
}
