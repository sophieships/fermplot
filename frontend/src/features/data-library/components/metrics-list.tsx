'use client';

import { IconChevronRight, IconSearch } from '@tabler/icons-react';
import { useEffect, useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { Checkbox } from '@/components/ui/checkbox';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { cn } from '@/lib/utils';
import type { MetricGroup } from '../lib/category-helpers';

interface MetricsListProps {
  groups: MetricGroup[];
  selectedMetricCode: string | null;
  onSelectMetric: (code: string) => void;
  searchQuery: string;
  onSearchChange: (query: string) => void;
  showAdminFilters?: boolean;
  includeInactive?: boolean;
  includeUnreviewed?: boolean;
  onIncludeInactiveChange?: (value: boolean) => void;
  onIncludeUnreviewedChange?: (value: boolean) => void;
}

export function MetricsList({
  groups,
  selectedMetricCode,
  onSelectMetric,
  searchQuery,
  onSearchChange,
  showAdminFilters = false,
  includeInactive = false,
  includeUnreviewed = false,
  onIncludeInactiveChange,
  onIncludeUnreviewedChange,
}: MetricsListProps) {
  const [openCategories, setOpenCategories] = useState<Set<string>>(
    () => new Set(groups.map((g) => g.category))
  );

  useEffect(() => {
    setOpenCategories((prev) => {
      const newCategories = groups.filter((g) => !prev.has(g.category));
      if (newCategories.length === 0) return prev;
      const next = new Set(prev);
      for (const g of newCategories) next.add(g.category);
      return next;
    });
  }, [groups]);

  const toggleCategory = (category: string) => {
    setOpenCategories((prev) => {
      const next = new Set(prev);
      if (next.has(category)) {
        next.delete(category);
      } else {
        next.add(category);
      }
      return next;
    });
  };

  return (
    <div className="flex h-full flex-col gap-4">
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
                onCheckedChange={(checked) => onIncludeInactiveChange?.(Boolean(checked))}
              />
              <Label htmlFor="include-inactive">Include inactive</Label>
            </div>
            <div className="flex items-center gap-2">
              <Checkbox
                id="include-unreviewed"
                checked={includeUnreviewed}
                onCheckedChange={(checked) => onIncludeUnreviewedChange?.(Boolean(checked))}
              />
              <Label htmlFor="include-unreviewed">Include unreviewed</Label>
            </div>
          </div>
        </div>
      )}

      <div className="flex-1 space-y-2 overflow-y-auto">
        {groups.map((group) => (
          <Collapsible
            key={group.category}
            open={openCategories.has(group.category)}
            onOpenChange={() => toggleCategory(group.category)}
          >
            <CollapsibleTrigger className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-sm font-medium hover:bg-accent">
              <IconChevronRight
                className={cn(
                  'h-4 w-4 transition-transform',
                  openCategories.has(group.category) && 'rotate-90'
                )}
              />
              <span className="flex-1 text-left">{group.label}</span>
              <Badge variant="secondary" className="ml-auto">
                {group.metrics.length}
              </Badge>
            </CollapsibleTrigger>

            <CollapsibleContent className="mt-1 space-y-1 pl-6">
              {group.metrics.map((metric) => (
                <button
                  type="button"
                  key={metric.code}
                  onClick={() => onSelectMetric(metric.code)}
                  className={cn(
                    'flex w-full items-start gap-2 rounded-md px-3 py-2 text-left text-sm transition-colors hover:bg-accent',
                    selectedMetricCode === metric.code && 'bg-accent font-medium'
                  )}
                >
                  <div className="flex-1 overflow-hidden">
                    <div className="truncate">{metric.display_name}</div>
                    <div className="truncate text-xs text-muted-foreground">{metric.code}</div>
                  </div>
                  {!metric.is_active && (
                    <Badge variant="outline" className="text-xs">
                      Inactive
                    </Badge>
                  )}
                  {!metric.is_reviewed && (
                    <Badge variant="outline" className="text-xs">
                      Unreviewed
                    </Badge>
                  )}
                </button>
              ))}
            </CollapsibleContent>
          </Collapsible>
        ))}
      </div>
    </div>
  );
}
