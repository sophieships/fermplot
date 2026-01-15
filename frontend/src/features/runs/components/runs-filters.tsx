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
import {
  CellLineType,
  type GroupingOption,
  ProcessControlType,
  RunStatus,
  type RunsFilterState,
} from '../types';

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
  // Handle search input with debounce (implement debounce hook separately)
  const handleSearchChange = (value: string) => {
    onFiltersChange({ searchQuery: value });
  };

  // Clear all filters
  const handleClearFilters = () => {
    onFiltersChange({
      status: 'all',
      cellLine: 'all',
      processControl: 'all',
      searchQuery: '',
    });
  };

  // Check if any filters are active
  const hasActiveFilters =
    filters.status !== 'all' ||
    filters.cellLine !== 'all' ||
    filters.processControl !== 'all' ||
    filters.searchQuery.length > 0;

  return (
    <div className="space-y-2">
      {/* Main toolbar: filters on left, count/actions on right */}
      <div className="flex flex-col sm:flex-row sm:items-center gap-2 justify-between">
        {/* Left: primary filters */}
        <div className="flex flex-col sm:flex-row gap-2 flex-1">
          {/* Search input */}
          <div className="relative flex-1 min-w-[200px] max-w-md lg:max-w-lg xl:max-w-xl">
            <IconSearch className="absolute left-3 top-1/2 transform -translate-y-1/2 text-gray-400 h-4 w-4" />
            <Input
              placeholder="Search runs..."
              value={filters.searchQuery}
              onChange={(e) => handleSearchChange(e.target.value)}
              className="pl-9"
            />
          </div>

          {/* Status filter */}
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

          {/* Cell Line filter */}
          <Select
            value={filters.cellLine}
            onValueChange={(value) => onFiltersChange({ cellLine: value as CellLineType | 'all' })}
          >
            <SelectTrigger className="w-[140px] lg:w-[150px]">
              <SelectValue placeholder="Cell Line" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Cell Lines</SelectItem>
              <SelectItem value={CellLineType.CHO_K1}>CHO-K1</SelectItem>
              <SelectItem value={CellLineType.CHO_DG44}>CHO-DG44</SelectItem>
              <SelectItem value={CellLineType.CHO_S}>CHO-S</SelectItem>
              <SelectItem value={CellLineType.HEK293}>HEK293</SelectItem>
              <SelectItem value={CellLineType.NS0}>NS0</SelectItem>
              <SelectItem value={CellLineType.SP20}>SP2/0</SelectItem>
              <SelectItem value={CellLineType.VERO}>Vero</SelectItem>
              <SelectItem value={CellLineType.OTHER}>Other</SelectItem>
            </SelectContent>
          </Select>

          {/* Process Control filter */}
          <Select
            value={filters.processControl}
            onValueChange={(value) =>
              onFiltersChange({ processControl: value as ProcessControlType | 'all' })
            }
          >
            <SelectTrigger className="w-[140px] lg:w-[160px]">
              <SelectValue placeholder="Process Control" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Types</SelectItem>
              <SelectItem value={ProcessControlType.AUTOMATED}>Automated</SelectItem>
              <SelectItem value={ProcessControlType.SEMI_AUTOMATED}>Semi-automated</SelectItem>
              <SelectItem value={ProcessControlType.MANUAL}>Manual</SelectItem>
            </SelectContent>
          </Select>

          {/* Group By selector */}
          <Select
            value={groupBy}
            onValueChange={(value) => onGroupByChange(value as GroupingOption)}
          >
            <SelectTrigger className="w-[160px] lg:w-[170px]">
              <SelectValue placeholder="Group by..." />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="experiment">Group by Experiment</SelectItem>
              <SelectItem value="cellLine">Group by Cell Line</SelectItem>
              <SelectItem value="status">Group by Status</SelectItem>
              <SelectItem value="none">No Grouping</SelectItem>
            </SelectContent>
          </Select>

          {/* Additional filter button (placeholder for future) */}
          <Button variant="outline" size="sm">
            <IconFilter className="h-4 w-4 mr-1" />
            More filters
          </Button>
        </div>

        {/* Right: count and actions */}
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

      {/* Secondary: filter chips and clear all */}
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
            {filters.cellLine !== 'all' && (
              <Badge variant="outline" className="pl-2 pr-1">
                <span>Cell line: {filters.cellLine}</span>
                <button
                  type="button"
                  aria-label="Clear cell line filter"
                  className="ml-1 rounded hover:bg-accent/50 p-0.5"
                  onClick={() => onFiltersChange({ cellLine: 'all' })}
                >
                  <IconX className="h-3 w-3" />
                </button>
              </Badge>
            )}
            {filters.processControl !== 'all' && (
              <Badge variant="outline" className="pl-2 pr-1">
                <span>Control: {filters.processControl}</span>
                <button
                  type="button"
                  aria-label="Clear process control filter"
                  className="ml-1 rounded hover:bg-accent/50 p-0.5"
                  onClick={() => onFiltersChange({ processControl: 'all' })}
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
