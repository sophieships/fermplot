'use client';

import { IconChevronRight } from '@tabler/icons-react';
import { useEffect, useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { cn } from '@/lib/utils';
import type { MetricGroup } from '../lib/category-helpers';

interface MetricsListProps {
  groups: MetricGroup[];
  selectedMetricCode: string | null;
  onSelectMetric: (code: string) => void;
}

export function MetricsList({ groups, selectedMetricCode, onSelectMetric }: MetricsListProps) {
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
    <div className="h-full space-y-2 overflow-y-auto">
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
  );
}
