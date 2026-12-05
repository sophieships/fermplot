'use client';

import { IconChevronDown, IconChevronRight } from '@tabler/icons-react';
import { countLabel } from '@/lib/count-label';
import { cn } from '@/lib/utils';

interface GroupRowProps {
  groupKey: string;
  groupName: string;
  groupCount: number;
  isExpanded: boolean;
  controls: string;
  columnCount: number;
  onToggle: (groupKey: string) => void;
}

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
            // 29, not 30: the cell draws the row's 1px rule under it and the spec's 30 is the whole row.
            'flex h-[29px] w-full items-center px-2.5 text-left text-xs',
            // eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160)
            'focus-visible:ring-ring/50 transition-colors outline-none hover:bg-[color-mix(in_srgb,var(--accent)_55%,var(--muted))] focus-visible:ring-[3px]'
          )}
        >
          <Chevron
            aria-hidden="true"
            className="text-muted-foreground mr-[7px] size-3.5 shrink-0"
          />
          <span className="text-foreground font-medium">{groupName}</span>
          <span className="ml-2 font-mono tabular-nums">{countLabel(groupCount, 'run')} here</span>
        </button>
      </td>
    </tr>
  );
}
