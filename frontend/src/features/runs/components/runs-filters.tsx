'use client';

import { IconDownload, IconFilter, IconSearch, IconX } from '@tabler/icons-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { type GroupingOption, RunStatus, type RunsFilterState } from '../types';

interface RunsFiltersProps {
  filters: RunsFilterState;
  onFiltersChange: (filters: Partial<RunsFilterState>) => void;
  groupBy: GroupingOption;
  onGroupByChange: (groupBy: GroupingOption) => void;
  totalCount: number;
  filteredCount: number;
  onExport: () => void;
  showExport: boolean;
}

export function RunsFilters({
  filters,
  onFiltersChange,
  groupBy,
  onGroupByChange,
  totalCount,
  filteredCount,
  onExport,
  showExport,
}: RunsFiltersProps) {
  const handleSearchChange = (value: string) => {
    onFiltersChange({ searchQuery: value });
  };

  const handleClearFilters = () => {
    onFiltersChange({
      status: 'all',
      searchQuery: '',
    });
  };

  const hasActiveFilters = filters.status !== 'all' || filters.searchQuery.length > 0;

  return (
    <div className="space-y-2">
      <div className="flex flex-col sm:flex-row sm:items-center gap-2 justify-between">
        <div className="flex flex-col sm:flex-row gap-2 flex-1">
          <div className="relative flex-1 min-w-[200px] max-w-md lg:max-w-lg xl:max-w-xl">
            <IconSearch className="absolute left-3 top-1/2 transform -translate-y-1/2 text-gray-400 h-4 w-4" />
            <Input
              placeholder="Search runs..."
              value={filters.searchQuery}
              onChange={(e) => handleSearchChange(e.target.value)}
              className="pl-9"
            />
          </div>

          <Select
            value={filters.status}
            onValueChange={(value) => onFiltersChange({ status: value as RunStatus | 'all' })}
          >
            <SelectTrigger className="w-[140px] lg:w-[150px]">
              <SelectValue placeholder="Status" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Status</SelectItem>
              <SelectItem value={RunStatus.PENDING}>Pending</SelectItem>
              <SelectItem value={RunStatus.RUNNING}>Running</SelectItem>
              <SelectItem value={RunStatus.COMPLETED}>Completed</SelectItem>
              <SelectItem value={RunStatus.FAILED}>Failed</SelectItem>
              <SelectItem value={RunStatus.ABORTED}>Aborted</SelectItem>
            </SelectContent>
          </Select>

          <Select
            value={groupBy}
            onValueChange={(value) => onGroupByChange(value as GroupingOption)}
          >
            <SelectTrigger className="w-[160px] lg:w-[170px]">
              <SelectValue placeholder="Group by..." />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="experiment">Group by Experiment</SelectItem>
              <SelectItem value="status">Group by Status</SelectItem>
              <SelectItem value="none">No Grouping</SelectItem>
            </SelectContent>
          </Select>

          <Button variant="outline" size="sm">
            <IconFilter className="h-4 w-4 mr-1" />
            More filters
          </Button>
        </div>

        <div className="flex items-center justify-end gap-2 shrink-0">
          <p className="text-sm text-gray-500 dark:text-gray-400 whitespace-nowrap">
            Showing {filteredCount} of {totalCount}
          </p>
          {showExport && (
            <Button variant="outline" size="sm" onClick={onExport}>
              <IconDownload className="h-4 w-4 mr-2" />
              Export CSV
            </Button>
          )}
        </div>
      </div>

      {hasActiveFilters && (
        <div className="flex items-center justify-between gap-2">
          <div className="flex flex-wrap gap-2">
            {filters.status !== 'all' && (
              <Badge variant="outline" className="pl-2 pr-1">
                <span>Status: {filters.status}</span>
                <button
                  type="button"
                  aria-label="Clear status filter"
                  className="ml-1 rounded hover:bg-accent/50 p-0.5"
                  onClick={() => onFiltersChange({ status: 'all' })}
                >
                  <IconX className="h-3 w-3" />
                </button>
              </Badge>
            )}
            {filters.searchQuery && (
              <Badge variant="outline" className="pl-2 pr-1">
                <span>Search: &ldquo;{filters.searchQuery}&rdquo;</span>
                <button
                  type="button"
                  aria-label="Clear search query"
                  className="ml-1 rounded hover:bg-accent/50 p-0.5"
                  onClick={() => onFiltersChange({ searchQuery: '' })}
                >
                  <IconX className="h-3 w-3" />
                </button>
              </Badge>
            )}
          </div>
          <Button variant="ghost" size="sm" onClick={handleClearFilters} className="text-xs">
            <IconX className="h-3 w-3 mr-1" />
            Clear all
          </Button>
        </div>
      )}
    </div>
  );
}
