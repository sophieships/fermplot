"use client";

import { ICellRendererParams } from 'ag-grid-community';
import { IconChevronDown, IconChevronRight } from '@tabler/icons-react';
import { cn } from '@/lib/utils';
import { GroupedRow } from '../lib/grouping';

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
    <div
      className={cn(
        "flex items-center gap-2 py-2 px-2 w-full",
        "bg-gray-50 dark:bg-gray-800/50",
        "border-l-4 border-blue-500",
        "cursor-pointer hover:bg-gray-100 dark:hover:bg-gray-700/50",
        "transition-colors duration-150"
      )}
      onClick={handleClick}
      role="button"
      tabIndex={0}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          handleClick();
        }
      }}
    >
      {/* Expand/Collapse Icon */}
      <div className="flex-shrink-0">
        {isExpanded ? (
          <IconChevronDown className="h-4 w-4 text-gray-600 dark:text-gray-400" />
        ) : (
          <IconChevronRight className="h-4 w-4 text-gray-600 dark:text-gray-400" />
        )}
      </div>

      {/* Group Name */}
      <span className="font-semibold text-gray-900 dark:text-gray-100">
        {groupName}
      </span>

      {/* Count Badge */}
      <span className={cn(
        "inline-flex items-center px-2 py-1 rounded-full text-xs font-medium",
        "bg-blue-100 text-blue-800 dark:bg-blue-900/50 dark:text-blue-300"
      )}>
        {groupCount} {groupCount === 1 ? 'run' : 'runs'}
      </span>

      {/* Expansion State Indicator */}
      <span className="ml-auto text-xs text-gray-500 dark:text-gray-400">
        {isExpanded ? 'Expanded' : 'Collapsed'}
      </span>
    </div>
  );
}