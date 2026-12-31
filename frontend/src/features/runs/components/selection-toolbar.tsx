import * as ToolbarPrimitive from '@radix-ui/react-toolbar';
import { IconArchive, IconArrowsLeftRight, IconDownload } from '@tabler/icons-react';
import { DownloadExcel } from '@/components/download-excel';
import { buttonVariants } from '@/components/ui/button';
import { countLabel, pluralize } from '@/lib/count-label';
import { cn } from '@/lib/utils';
import { MAX_COMPARISON_RUNS } from '@/lib/validation/runs.schema';
import { MAX_RUNS } from '../lib/setup-rows';
import { RunSetupButton } from './run-setup-button';
import { VesselSheetsButton } from './vessel-sheets-button';

interface SelectionToolbarProps {
  selectedCount: number;
  reload?: () => void;
  runIds?: readonly string[];
  compareLimit?: number;
  onClearSelection: () => void;
  onExport: () => void;
  onCompare: () => void;
  onArchive?: () => void;
  docked?: boolean;
  ref?: React.Ref<HTMLDivElement>;
  className?: string;
}

// Radix Toolbar: one Tab stop with arrow keys inside. Width capped and height a minimum:
// one unbreakable line was 601px and gave the page a horizontal scrollbar at 375 (#570).
// `inset-x-0 mx-auto`, not `left-1/2` + transform: `left:50%` halves the width the box may
// wrap into, and the transform never gives it back.
export function SelectionToolbar({
  selectedCount,
  reload,
  runIds,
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
  const capSentence = `Compare takes at most ${countLabel(compareLimit, 'run')}.`;
  const compareReason = overCap ? `${capSentence} ${selectedCount} are selected.` : undefined;
  const runsWord = pluralize(selectedCount, 'run');

  return (
    <ToolbarPrimitive.Root
      ref={ref}
      aria-label="Selection actions"
      data-testid="runs-selection-toolbar"
      data-placement={docked ? 'docked' : 'floating'}
      className={cn(
        // eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160)
        'bg-popover text-popover-foreground pointer-events-auto z-25 mx-auto flex max-w-full min-h-[46px] w-fit flex-wrap items-center justify-center gap-2 rounded-lg border py-1.5 pr-2 pl-3.5 shadow-[0_8px_24px_color-mix(in_srgb,var(--foreground)_18%,transparent)]',
        docked ? 'relative shrink-0' : 'absolute inset-x-0 bottom-[22px]',
        className
      )}
    >
      <span className="text-sm font-medium whitespace-nowrap" title={capSentence}>
        <span className="font-mono text-mono tabular-nums">{selectedCount}</span> of{' '}
        <span className="font-mono text-mono tabular-nums">{compareLimit}</span> selected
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

      {runIds && runIds.length <= MAX_RUNS && <RunSetupButton runIds={runIds} reload={reload} />}
      {runIds && <VesselSheetsButton ids={runIds} />}
      {runIds && <DownloadExcel selection={runIds} />}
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
