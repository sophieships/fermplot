'use client';

import * as ToolbarPrimitive from '@radix-ui/react-toolbar';
import { IconArchive, IconArrowsLeftRight, IconDownload } from '@tabler/icons-react';
import { buttonVariants } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { MAX_COMPARISON_RUNS } from '@/lib/validation/runs.schema';

interface SelectionToolbarProps {
  selectedCount: number;
  /** The cohort cap Compare enforces; the bar says how much of it is spent. */
  compareLimit?: number;
  onClearSelection: () => void;
  /**
   * CSV, and only CSV.
   *
   * The design's bar carries Compare, Export CSV, Archive and Clear; JSON is not one of
   * them, and a format parameter with one caller and one value is a second format the
   * screen has no button for.
   */
  onExport: () => void;
  onCompare: () => void;
  /**
   * Archive, or nothing at all.
   *
   * Absent rather than disabled for a reader who cannot archive: a greyed-out control is a
   * standing invitation to work out why, and the answer — "you are not an admin" — is not
   * something they can act on from here.
   */
  onArchive?: () => void;
  /**
   * In the flow under the content, rather than floating over it.
   *
   * The floating bar is centred in the content column with the pagination footer's two
   * halves either side of it; in a column too narrow for all three the bar spans the
   * width and sits on the footer, and the way to the next page is under it until the
   * selection is cleared (#570). Docked, the bar takes its own row below the table and
   * covers nothing.
   */
  docked?: boolean;
  /** The bar's root, for whoever has to measure it — see `useDockedSelectionBar`. */
  ref?: React.Ref<HTMLDivElement>;
  className?: string;
}

/**
 * What the selection can be turned into, pinned above the content while it exists.
 *
 * A Radix Toolbar rather than a row of buttons: one Tab stop with arrow keys inside it, so
 * a bar that appears under the reader's hands does not add five stops to every traversal
 * of the page. Non-modal and pinned to the content area, not the viewport, so it never
 * covers the sidebar or a dialog.
 *
 * The bar is bounded by the content column and wraps inside it. A bar that lays its seven
 * controls out on one unbreakable line is 601px wide with three runs selected, which at
 * 375 gave the *page* a horizontal scrollbar the moment a checkbox was ticked (#570) --
 * so the width is capped rather than left to the contents, and the height is a minimum
 * rather than a fixed 46 so a second row has somewhere to go.
 *
 * Centred with `inset-x-0 mx-auto`, not `left-1/2` and a transform: an absolutely
 * positioned box shrinks to fit the space from its `left` to the container's right edge,
 * so `left:50%` halved the width it was allowed to wrap into and stacked the bar four
 * rows high at 375. The transform is paint-time and never gave the width back.
 *
 * Floating only where there is room to float: see `docked`.
 */
export function SelectionToolbar({
  selectedCount,
  compareLimit = MAX_COMPARISON_RUNS,
  onClearSelection,
  onExport,
  onCompare,
  onArchive,
  docked = false,
  ref,
  className,
}: SelectionToolbarProps) {
  if (selectedCount === 0) return null;

  const overCap = selectedCount > compareLimit;
  const capSentence = `Compare takes at most ${compareLimit} runs.`;
  const compareReason = overCap
    ? `${capSentence} ${selectedCount} are selected.`
    : undefined;
  const runsWord = selectedCount === 1 ? 'run' : 'runs';

  return (
    <ToolbarPrimitive.Root
      ref={ref}
      aria-label="Selection actions"
      data-testid="runs-selection-toolbar"
      data-placement={docked ? 'docked' : 'floating'}
      className={cn(
        'bg-popover text-popover-foreground pointer-events-auto z-25 mx-auto flex max-w-full min-h-[46px] w-fit flex-wrap items-center justify-center gap-2 rounded-lg border py-1.5 pr-2 pl-3.5 shadow-[0_8px_24px_color-mix(in_srgb,var(--foreground)_18%,transparent)]',
        docked ? 'relative shrink-0' : 'absolute inset-x-0 bottom-[22px]',
        className
      )}
    >
      {/* The cap is stated before it is hit, not only when Compare refuses: a reader
          selecting a thirteenth run should already know what it costs. One sentence
          rather than two, because two cost 110px the phone does not have. */}
      <span className="text-sm font-medium whitespace-nowrap" title={capSentence}>
        <span className="font-mono text-[13px] tabular-nums">{selectedCount}</span> of{' '}
        <span className="font-mono text-[13px] tabular-nums">{compareLimit}</span> selected
      </span>

      <ToolbarPrimitive.Separator className="bg-border mx-1 h-5 w-px" />

      <ToolbarPrimitive.Button
        onClick={onCompare}
        disabled={overCap}
        title={compareReason}
        aria-label={`Compare ${selectedCount} ${runsWord}`}
        data-testid="compare-runs-button"
        className={cn(buttonVariants({ size: 'sm' }), 'shrink-0')}
      >
        <IconArrowsLeftRight aria-hidden="true" className="size-4" />
        Compare
        {/* The count is already in the sentence to the left; repeating it is 40px a
            phone spends on a number it can read twice. */}
        <span className="hidden sm:inline">{` ${selectedCount} ${runsWord}`}</span>
      </ToolbarPrimitive.Button>

      <ToolbarPrimitive.Button
        onClick={onExport}
        aria-label="Export CSV"
        className={cn(buttonVariants({ variant: 'secondary', size: 'sm' }), 'shrink-0')}
      >
        <IconDownload aria-hidden="true" className="size-4" />
        <span className="hidden sm:inline">{'Export '}</span>CSV
      </ToolbarPrimitive.Button>

      {onArchive ? (
        <ToolbarPrimitive.Button
          onClick={onArchive}
          aria-label="Archive"
          data-testid="archive-runs-button"
          className={cn(buttonVariants({ variant: 'ghost', size: 'sm' }), 'shrink-0')}
        >
          <IconArchive aria-hidden="true" className="size-4" />
          <span className="hidden sm:inline">Archive…</span>
        </ToolbarPrimitive.Button>
      ) : null}

      <ToolbarPrimitive.Separator className="bg-border mx-1 h-5 w-px" />

      <ToolbarPrimitive.Button
        onClick={onClearSelection}
        className={cn(buttonVariants({ variant: 'ghost', size: 'sm' }), 'shrink-0')}
      >
        Clear
      </ToolbarPrimitive.Button>

      {compareReason ? (
        // Announced, not only shown in a tooltip: `title` never reaches a keyboard user.
        <span className="sr-only" role="status">
          {compareReason}
        </span>
      ) : null}
    </ToolbarPrimitive.Root>
  );
}
