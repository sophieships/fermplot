import { IconDatabase } from '@tabler/icons-react';
import { EmptyState } from '@/components/empty-state';
import { Button } from '@/components/ui/button';

interface MetricsEmptyStateProps {
  searchQuery?: string;
  filtered?: boolean;
  onReset?: () => void;
}

export function MetricsEmptyState({
  searchQuery,
  filtered = false,
  onReset,
}: MetricsEmptyStateProps) {
  const hasSearch = searchQuery && searchQuery.trim().length > 0;
  let title = 'No metrics yet';
  if (hasSearch) title = `No metrics match "${searchQuery}"`;
  else if (filtered) title = 'No metrics match these filters';

  return (
    <EmptyState
      className="h-full"
      icon={IconDatabase}
      title={title}
      description={
        !hasSearch && !filtered
          ? 'Metrics define the measurements and units used in your runs.'
          : undefined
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
