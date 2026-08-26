'use client';

import {
  IconBaselineDensityMedium,
  IconBaselineDensitySmall,
  IconChevronDown,
  IconDownload,
  IconLayoutRows,
  IconSearch,
} from '@tabler/icons-react';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Input } from '@/components/ui/input';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import { cn } from '@/lib/utils';
import type { GroupingOption, RunsDensity } from '../types';

/** The grouping menu's items, in the design's order. */
const GROUPINGS: readonly { id: GroupingOption; label: string }[] = [
  { id: 'experiment', label: 'Grouped by experiment' },
  { id: 'program', label: 'Grouped by program' },
  { id: 'site', label: 'Grouped by site' },
  { id: 'none', label: 'No grouping' },
];

interface RunsToolbarProps {
  searchQuery: string;
  onSearchChange: (value: string) => void;
  groupBy: GroupingOption;
  onGroupByChange: (groupBy: GroupingOption) => void;
  density: RunsDensity;
  onDensityChange: (density: RunsDensity) => void;
  onExport: () => void;
  /** Hidden while the selection bar owns the export, so one screen has one Export CSV. */
  showExport: boolean;
  /** The add-column control, which needs the metrics catalog the table's owner holds. */
  addColumn?: React.ReactNode;
}

/**
 * The control row under the filter chips: search, grouping, density, columns, export.
 *
 * Separate from the chips above it because the two answer different questions — the chips
 * say what the list is restricted to, these say how what is left is arranged.
 */
export function RunsToolbar({
  searchQuery,
  onSearchChange,
  groupBy,
  onGroupByChange,
  density,
  onDensityChange,
  onExport,
  showExport,
  addColumn,
}: RunsToolbarProps) {
  const grouping = GROUPINGS.find((option) => option.id === groupBy) ?? GROUPINGS[3];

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

      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="outline" size="sm" className="font-normal">
            <IconLayoutRows aria-hidden="true" className="size-4" />
            {grouping.label}
            <IconChevronDown aria-hidden="true" className="text-muted-foreground size-3.5" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start">
          {GROUPINGS.map((option) => (
            <DropdownMenuItem key={option.id} onSelect={() => onGroupByChange(option.id)}>
              {option.label}
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>

      <span className="flex-1" />

      <ToggleGroup
        type="single"
        value={density}
        aria-label="Row density"
        // A ToggleGroup can be emptied by pressing the active item; a table has a density
        // either way, so an empty value is ignored rather than treated as a choice.
        onValueChange={(value) => {
          if (value === 'comfortable' || value === 'compact') onDensityChange(value);
        }}
        className="bg-card gap-0.5 rounded-md border p-0.5"
      >
        {(
          [
            ['comfortable', 'Comfortable', IconBaselineDensityMedium],
            ['compact', 'Compact', IconBaselineDensitySmall],
          ] as const
        ).map(([value, label, Icon]) => (
          <ToggleGroupItem
            key={value}
            value={value}
            className={cn(
              'text-muted-foreground data-[state=on]:bg-accent data-[state=on]:text-accent-foreground h-6 gap-1.5 rounded px-2 text-xs font-medium'
            )}
          >
            <Icon aria-hidden="true" className="size-3.5" />
            {label}
          </ToggleGroupItem>
        ))}
      </ToggleGroup>

      {addColumn}

      {showExport ? (
        // The scope is stated because it is narrower than the spec's ("the toolbar's
        // Export CSV exports the filter"): the file holds the rows on screen. Widening it
        // is not one request -- `GET /runs` caps `limit` at 200 and a filter can match
        // 1,010 -- so it would be a paging loop, which is a decision, not a nit.
        <Button
          variant="secondary"
          size="sm"
          onClick={onExport}
          title="Exports the runs on this page, not every run these filters match."
        >
          <IconDownload aria-hidden="true" className="size-4" />
          Export CSV
        </Button>
      ) : null}
    </div>
  );
}
