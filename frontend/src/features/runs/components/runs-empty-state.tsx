import { IconDatabase, IconPlus, IconUpload } from '@tabler/icons-react';
import { Button } from '@/components/ui/button';

interface RunsEmptyStateProps {
  hasFilters?: boolean;
  onClearFilters?: () => void;
}

export function RunsEmptyState({ hasFilters = false, onClearFilters }: RunsEmptyStateProps) {
  if (hasFilters) {
    return (
      <div className="flex flex-col items-center justify-center py-16 px-4 text-center min-h-[50vh]">
        <IconDatabase className="h-12 w-12 text-gray-400 mb-4" />
        <h3 className="text-lg font-semibold mb-2">No runs match your filters</h3>
        <p className="text-gray-500 dark:text-gray-400 mb-4 max-w-md">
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
      <IconDatabase className="h-12 w-12 text-gray-400 mb-4" />
      <h3 className="text-lg font-semibold mb-2">No bioprocess runs yet</h3>
      <p className="text-gray-500 dark:text-gray-400 mb-6 max-w-md">
        Start tracking your bioprocess runs to monitor experiments, analyze trends, and optimize
        your processes.
      </p>
      <div className="flex gap-3">
        <Button>
          <IconPlus className="h-4 w-4 mr-2" />
          Create Run
        </Button>
        <Button variant="outline">
          <IconUpload className="h-4 w-4 mr-2" />
          Import Data
        </Button>
      </div>
    </div>
  );
}
