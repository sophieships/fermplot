'use client';

import { IconChevronDown, IconChevronRight } from '@tabler/icons-react';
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
    <tr className="h-[30px]">
      <td colSpan={columnCount} className="bg-muted text-muted-foreground border-b p-0">
        <button
          type="button"
          aria-expanded={isExpanded}
          aria-controls={controls}
          onClick={() => onToggle(groupKey)}
          className={cn(
            // 29 and not 30: the cell draws the row's 1px rule under it, and the spec's
            // 30 is the whole row. A data row gets the same total from its `tr` height,
            // which its cells' content never has to fight.
            'flex h-[29px] w-full items-center px-2.5 text-left text-xs',
            'focus-visible:ring-ring/50 transition-colors outline-none hover:bg-[color-mix(in_srgb,var(--accent)_55%,var(--muted))] focus-visible:ring-[3px]'
          )}
        >
          <Chevron aria-hidden="true" className="text-muted-foreground mr-[7px] size-3.5 shrink-0" />
          <span className="text-foreground font-medium">{groupName}</span>
          {/* The count is the group's size *on this page*, said in words rather than left
              for the reader to assume it is the experiment's total. */}
          <span className="ml-2 font-mono tabular-nums">
            {groupCount} {groupCount === 1 ? 'run' : 'runs'} here
          </span>
        </button>
      </td>
    </tr>
  );
}
