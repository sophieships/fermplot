import { IconDatabase } from '@tabler/icons-react';
import { EmptyState } from '@/components/empty-state';
import { Button } from '@/components/ui/button';

interface MetricsEmptyStateProps {
  searchQuery?: string;
  onReset?: () => void;
}

export function MetricsEmptyState({ searchQuery, onReset }: MetricsEmptyStateProps) {
  const hasSearch = searchQuery && searchQuery.trim().length > 0;

  return (
    <EmptyState
      className="h-full"
      icon={IconDatabase}
      title={hasSearch ? 'No metrics found' : 'No metrics available'}
      description={
        hasSearch
          ? `No metrics match "${searchQuery}". Try adjusting your search or filters.`
          : 'Get started by creating your first metric in the library.'
      }
      action={
        hasSearch && onReset ? (
          <Button variant="outline" onClick={onReset}>
            Clear search
          </Button>
        ) : undefined
      }
    />
  );
}
