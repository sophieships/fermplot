'use client';

import { IconSearch } from '@tabler/icons-react';
import { Input } from '@/components/ui/input';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import {
  type ExperimentStatusFilter,
  ExperimentStatusFilterSchema,
} from '@/lib/validation/experiments.schema';

const STATUS_OPTIONS: readonly {
  value: ExperimentStatusFilter | 'all';
  label: string;
}[] = [
  { value: 'all', label: 'All' },
  { value: 'planned', label: 'Planned' },
  { value: 'active', label: 'Active' },
  { value: 'completed', label: 'Completed' },
  { value: 'legacy', label: 'Unclassified' },
  { value: 'archived', label: 'Archived' },
];

interface ExperimentsToolbarProps {
  searchQuery: string;
  onSearchChange: (value: string) => void;
  status: ExperimentStatusFilter | null;
  onStatusChange: (status: ExperimentStatusFilter | null) => void;
}

export function ExperimentsToolbar({
  searchQuery,
  onSearchChange,
  status,
  onStatusChange,
}: ExperimentsToolbarProps) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <div className="relative w-full min-w-[200px] sm:w-66">
        <IconSearch
          aria-hidden="true"
          className="text-muted-foreground absolute top-1/2 left-3 size-4 -translate-y-1/2"
        />
        <Input
          type="search"
          aria-label="Search experiments"
          placeholder="Search experiments"
          value={searchQuery}
          onChange={(event) => onSearchChange(event.target.value)}
          className="h-8 pl-9"
        />
      </div>

      <ToggleGroup
        type="single"
        value={status ?? 'all'}
        aria-label="Experiment status"
        // A ToggleGroup can be emptied by pressing the active item; an empty value is ignored.
        onValueChange={(value) => {
          if (value === 'all') {
            onStatusChange(null);
            return;
          }
          const parsed = ExperimentStatusFilterSchema.safeParse(value);
          if (parsed.success) onStatusChange(parsed.data);
        }}
        className="bg-card flex-wrap gap-0.5 rounded-md border p-0.5"
      >
        {STATUS_OPTIONS.map((option) => (
          <ToggleGroupItem
            key={option.value}
            value={option.value}
            className="text-muted-foreground data-[state=on]:bg-accent data-[state=on]:text-accent-foreground h-6 rounded px-2 text-xs font-medium"
          >
            {option.label}
          </ToggleGroupItem>
        ))}
      </ToggleGroup>
    </div>
  );
}
