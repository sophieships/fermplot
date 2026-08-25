'use client';

import { IconChevronDown, IconChevronRight } from '@tabler/icons-react';
import type { ICellRendererParams } from 'ag-grid-community';
import { cn } from '@/lib/utils';
import type { GroupedRow } from '../lib/grouping';

interface GroupHeaderRendererProps extends ICellRendererParams {
  data: GroupedRow;
  onToggleGroup?: (groupKey: string) => void;
}

export function GroupHeaderRenderer({ data, onToggleGroup }: GroupHeaderRendererProps) {
  if (!data || data.rowType !== 'group') {
    return null;
  }

  const { groupName, groupCount, groupKey, isExpanded } = data;

  const handleClick = () => {
    if (groupKey && onToggleGroup) {
      onToggleGroup(groupKey);
    }
  };

  return (
    <button
      type="button"
      className={cn(
        'flex items-center gap-1.5 py-1.5 px-1.5 w-full',
        'bg-muted',
        'border-l-4 border-primary',
        'cursor-pointer hover:bg-accent',
        'transition-colors duration-150'
      )}
      onClick={handleClick}
    >
      {/* Expand/Collapse Icon */}
      <div className="flex-shrink-0">
        {isExpanded ? (
          <IconChevronDown className="h-4 w-4 text-muted-foreground" />
        ) : (
          <IconChevronRight className="h-4 w-4 text-muted-foreground" />
        )}
      </div>

      {/* Group Name */}
      <span className="font-semibold text-foreground">{groupName}</span>

      {/* Count Badge */}
      <span
        className={cn(
          'inline-flex items-center px-1.5 py-0.5 ml-1 rounded-full text-xs font-medium',
          'bg-accent text-accent-foreground'
        )}
      >
        {groupCount} {groupCount === 1 ? 'run' : 'runs'}
      </span>
    </button>
  );
}
