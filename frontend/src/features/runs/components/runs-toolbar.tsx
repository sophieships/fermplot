import {
  IconBaselineDensityMedium,
  IconBaselineDensitySmall,
  IconChevronDown,
  IconDownload,
  IconLayoutRows,
  IconLoader2,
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
import type { GroupingOption, RunsDensity } from '@/lib/run-types';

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
  onExport: (format: 'csv' | 'xlsx') => void;
  exporting: 'csv' | 'xlsx' | null;
  showExport: boolean;
  addColumn?: React.ReactNode;
}

export function RunsToolbar({
  searchQuery,
  onSearchChange,
  groupBy,
  onGroupByChange,
  density,
  onDensityChange,
  onExport,
  exporting,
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
          placeholder="Search runs, strains, media, notes"
          value={searchQuery}
          onChange={(event) => onSearchChange(event.target.value)}
          className="h-8 pl-9"
        />
      </div>

      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="picker" size="sm">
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
        // A ToggleGroup can be emptied by pressing the active item; an empty value is ignored.
        onValueChange={(value) => {
          if (value === 'comfortable' || value === 'compact') onDensityChange(value);
        }}
        variant="segmented"
      >
        {(
          [
            ['comfortable', 'Comfortable', IconBaselineDensityMedium],
            ['compact', 'Compact', IconBaselineDensitySmall],
          ] as const
        ).map(([value, label, Icon]) => (
          <ToggleGroupItem key={value} value={value}>
            <Icon aria-hidden="true" className="size-3.5" />
            {label}
          </ToggleGroupItem>
        ))}
      </ToggleGroup>

      {addColumn}

      {showExport &&
        (['csv', 'xlsx'] as const).map((format) => {
          const label = format === 'csv' ? 'CSV' : 'Excel';
          return (
            <Button
              key={format}
              variant="secondary"
              size="sm"
              onClick={() => onExport(format)}
              disabled={Boolean(exporting)}
              title={`Exports every run matching the current filters to one ${label} file.`}
            >
              {exporting === format ? (
                <IconLoader2 aria-hidden="true" className="size-4 animate-spin" />
              ) : (
                <IconDownload aria-hidden="true" className="size-4" />
              )}
              {exporting === format ? `Exporting ${label}…` : `Export ${label}`}
            </Button>
          );
        })}
    </div>
  );
}
