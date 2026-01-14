import { IconDatabase } from '@tabler/icons-react';
import { Button } from '@/components/ui/button';

interface MetricsEmptyStateProps {
  searchQuery?: string;
  onReset?: () => void;
}

export function MetricsEmptyState({ searchQuery, onReset }: MetricsEmptyStateProps) {
  const hasSearch = searchQuery && searchQuery.trim().length > 0;

  return (
    <div className="flex h-full flex-col items-center justify-center gap-4 p-8 text-center">
      <div className="rounded-full bg-muted p-6">
        <IconDatabase className="h-12 w-12 text-muted-foreground" />
      </div>

      <div className="space-y-2">
        <h3 className="text-lg font-semibold">
          {hasSearch ? 'No metrics found' : 'No metrics available'}
        </h3>
        <p className="text-sm text-muted-foreground">
          {hasSearch
            ? `No metrics match "${searchQuery}". Try adjusting your search or filters.`
            : 'Get started by creating your first metric in the library.'}
        </p>
      </div>

      {hasSearch && onReset && (
        <Button variant="outline" onClick={onReset}>
          Clear search
        </Button>
      )}
    </div>
  );
}
