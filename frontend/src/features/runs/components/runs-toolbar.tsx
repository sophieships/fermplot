'use client';

import { IconDownload, IconSearch } from '@tabler/icons-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import type { GroupingOption } from '../types';

interface RunsToolbarProps {
  searchQuery: string;
  onSearchChange: (value: string) => void;
  groupBy: GroupingOption;
  onGroupByChange: (groupBy: GroupingOption) => void;
  onExport: () => void;
  /** Hidden while the selection bar owns the export, so one screen has one Export CSV. */
  showExport: boolean;
  /** 1-based index of the first row on screen, or 0 when there are none. */
  rangeStart: number;
  rangeEnd: number;
  /** How many runs match the current filters, across every page. */
  filteredTotal: number;
}

/**
 * The control row under the filter chips: search, grouping, export.
 *
 * Separate from the chips above it because the two answer different questions — the chips
 * say what the list is restricted to, these say how what is left is arranged — and the
 * design gives them their own rows for that reason.
 */
export function RunsToolbar({
  searchQuery,
  onSearchChange,
  groupBy,
  onGroupByChange,
  onExport,
  showExport,
  rangeStart,
  rangeEnd,
  filteredTotal,
}: RunsToolbarProps) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <div className="relative w-full min-w-[200px] sm:w-66">
        <IconSearch
          aria-hidden="true"
          className="text-muted-foreground absolute top-1/2 left-3 size-4 -translate-y-1/2"
        />
        <Input
          aria-label="Search runs"
          placeholder="Search runs, programs, tags"
          value={searchQuery}
          onChange={(event) => onSearchChange(event.target.value)}
          className="h-8 pl-9"
        />
      </div>

      <Select value={groupBy} onValueChange={(value) => onGroupByChange(value as GroupingOption)}>
        <SelectTrigger size="sm" aria-label="Group runs by">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="experiment">Grouped by experiment</SelectItem>
          <SelectItem value="program">Grouped by program</SelectItem>
          <SelectItem value="site">Grouped by site</SelectItem>
          <SelectItem value="none">No grouping</SelectItem>
        </SelectContent>
      </Select>

      <span className="flex-1" />

      <p className="text-muted-foreground text-xs whitespace-nowrap">
        {filteredTotal === 0
          ? 'No matching runs'
          : `Showing ${rangeStart}\u2013${rangeEnd} of ${filteredTotal}`}
      </p>

      {showExport ? (
        <Button variant="secondary" size="sm" onClick={onExport}>
          <IconDownload aria-hidden="true" className="size-4" />
          Export CSV
        </Button>
      ) : null}
    </div>
  );
}
