'use client';

import { IconSearch } from '@tabler/icons-react';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';

interface MetricsFiltersProps {
  searchQuery: string;
  onSearchChange: (query: string) => void;
  showAdminFilters: boolean;
  includeInactive: boolean;
  includeUnreviewed: boolean;
  onIncludeInactiveChange: (value: boolean) => void;
  onIncludeUnreviewedChange: (value: boolean) => void;
}

export function MetricsFilters({
  searchQuery,
  onSearchChange,
  showAdminFilters,
  includeInactive,
  includeUnreviewed,
  onIncludeInactiveChange,
  onIncludeUnreviewedChange,
}: MetricsFiltersProps) {
  return (
    <div className="flex flex-col gap-4">
      <div className="relative">
        <IconSearch className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
        <Input
          type="text"
          placeholder="Search metrics..."
          value={searchQuery}
          onChange={(e) => onSearchChange(e.target.value)}
          className="pl-9"
        />
      </div>

      {showAdminFilters && (
        <div className="rounded-md border bg-muted/20 p-3">
          <p className="text-xs font-medium text-muted-foreground mb-2">Admin filters</p>
          <div className="space-y-2">
            <div className="flex items-center gap-2">
              <Checkbox
                id="include-inactive"
                checked={includeInactive}
                onCheckedChange={(checked) => onIncludeInactiveChange(Boolean(checked))}
              />
              <Label htmlFor="include-inactive">Include inactive</Label>
            </div>
            <div className="flex items-center gap-2">
              <Checkbox
                id="include-unreviewed"
                checked={includeUnreviewed}
                onCheckedChange={(checked) => onIncludeUnreviewedChange(Boolean(checked))}
              />
              <Label htmlFor="include-unreviewed">Include unreviewed</Label>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
