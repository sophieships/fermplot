'use client';

import { IconChevronDown, IconChevronRight } from '@tabler/icons-react';
import { TableCell, TableRow } from '@/components/ui/table';
import { cn } from '@/lib/utils';

interface GroupRowProps {
  /** The group's own key, passed straight back to the toggle handler. */
  groupKey: string;
  groupName: string;
  groupCount: number;
  isExpanded: boolean;
  /** The `id` of the region this row's rows live in, for `aria-controls`. */
  controls: string;
  /** Every column the table has, so the group spans the whole row. */
  columnCount: number;
  onToggle: (groupKey: string) => void;
}

/**
 * One group header, as a real table row.
 *
 * A single `<td colSpan>` holding a `<button aria-expanded aria-controls>`: the button is
 * the whole disclosure, and it sits in an ordinary cell rather than the `gridcell` the AG
 * Grid renderer put it in, where a screen reader had a control inside a grid cell with no
 * expanded state to announce at all.
 *
 * Group rows carry no checkbox — a group is not a run, and selecting one would mean
 * selecting rows the reader cannot see.
 */
export function GroupRow({
  groupKey,
  groupName,
  groupCount,
  isExpanded,
  controls,
  columnCount,
  onToggle,
}: GroupRowProps) {
  const Chevron = isExpanded ? IconChevronDown : IconChevronRight;
  return (
    <TableRow className="bg-muted/60 hover:bg-muted">
      <TableCell colSpan={columnCount} className="p-0">
        <button
          type="button"
          aria-expanded={isExpanded}
          aria-controls={controls}
          onClick={() => onToggle(groupKey)}
          className={cn(
            'flex w-full items-center gap-1.5 border-l-2 border-primary px-2 py-1.5 text-left',
            'transition-colors hover:bg-accent focus-visible:ring-ring/50 focus-visible:ring-[3px]',
            'outline-none'
          )}
        >
          <Chevron aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
          <span className="font-semibold text-foreground">{groupName}</span>
          <span className="ml-1 rounded-full bg-accent px-1.5 py-0.5 text-xs font-medium text-accent-foreground">
            {groupCount} {groupCount === 1 ? 'run' : 'runs'}
          </span>
        </button>
      </TableCell>
    </TableRow>
  );
}
