'use client';

import { IconArchive, IconChartLine, IconDownload, IconX } from '@tabler/icons-react';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';

interface SelectionToolbarProps {
  selectedCount: number;
  onClearSelection: () => void;
  onExport: (format: 'csv' | 'json') => void;
  onCompare?: () => void;
  compareDisabledReason?: string;
  onArchive?: () => void;
  archiveDisabledReason?: string;
  className?: string;
}

export function SelectionToolbar({
  selectedCount,
  onClearSelection,
  onExport,
  onCompare,
  compareDisabledReason,
  onArchive,
  archiveDisabledReason,
  className,
}: SelectionToolbarProps) {
  if (selectedCount === 0) return null;
  const compareReasonId = compareDisabledReason ? 'compare-disabled-reason' : undefined;
  const archiveReasonId = archiveDisabledReason ? 'archive-disabled-reason' : undefined;

  return (
    <div
      className={cn(
        // The selection bar is interactive chrome, so it wears --primary/--accent teal, not a
        // status colour: nothing about having runs selected is good, bad or in progress.
        'sticky top-0 z-20 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-primary/30 bg-accent/90 p-3 backdrop-blur supports-[backdrop-filter]:bg-accent/70',
        className
      )}
    >
      <div className="flex flex-wrap items-center gap-3">
        <div className="flex items-center gap-2">
          <div className="w-2 h-2 bg-primary rounded-full" />
          <span className="text-sm font-medium text-accent-foreground">
            {selectedCount} {selectedCount === 1 ? 'run' : 'runs'} selected
          </span>
        </div>

        <Button
          variant="ghost"
          size="sm"
          onClick={onClearSelection}
          className="text-primary hover:text-accent-foreground hover:bg-accent"
        >
          <IconX className="h-4 w-4 mr-1" />
          Clear selection
        </Button>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {onCompare && (
          <Button
            variant="outline"
            size="sm"
            onClick={onCompare}
            disabled={Boolean(compareDisabledReason)}
            title={compareDisabledReason}
            aria-describedby={compareReasonId}
            className="border-primary/30 text-primary hover:bg-accent hover:text-accent-foreground"
            data-testid="compare-runs-button"
          >
            <IconChartLine className="h-4 w-4 mr-2" />
            Compare
          </Button>
        )}
        {compareDisabledReason && (
          <span id={compareReasonId} className="max-w-48 text-xs text-muted-foreground">
            {compareDisabledReason}
          </span>
        )}

        {/* Below `sm` these three give up label text, which is what leaves room
            for the selection count and Compare on one or two lines of a 390px
            phone. `sm`, not the `md` the chart and the assays table switch on: a
            row of buttons runs out of room before a table does.

            The two exports keep a visible CSV/JSON and shed only the word
            "Export" -- they draw the same download glyph, so going icon-only
            would leave a sighted user two identical buttons and a guess at which
            format they were about to get. Archive does go icon-only: a lone
            archive-box glyph is not mistakable for anything else here.

            Each keeps an `aria-label` equal to its full visible label, which is
            the accessible name at every width -- so what a screen reader
            announces does not change with the viewport, and
            `runs-toolbar-wrap.test.tsx` can query these buttons by name. A test
            pins the two together; keep them in sync. */}
        <Button
          variant="outline"
          size="sm"
          onClick={() => onExport('csv')}
          aria-label="Export CSV"
          className="border-primary/30 text-primary hover:bg-accent hover:text-accent-foreground"
        >
          <IconDownload className="h-4 w-4 mr-1 sm:mr-2" />
          <span className="hidden sm:inline">{'Export '}</span>CSV
        </Button>

        <Button
          variant="outline"
          size="sm"
          onClick={() => onExport('json')}
          aria-label="Export JSON"
          className="border-primary/30 text-primary hover:bg-accent hover:text-accent-foreground"
        >
          <IconDownload className="h-4 w-4 mr-1 sm:mr-2" />
          <span className="hidden sm:inline">{'Export '}</span>JSON
        </Button>

        {/* "Archive", never "Delete": DELETE /runs/{id} sets status = 'archived' and
            hard-deletes nothing, so the label has to describe what actually happens. */}
        {onArchive && (
          <Button
            variant="outline"
            size="sm"
            onClick={onArchive}
            disabled={Boolean(archiveDisabledReason)}
            title={archiveDisabledReason}
            aria-describedby={archiveReasonId}
            aria-label="Archive"
            className="border-error/30 text-error hover:bg-error-bg hover:text-error"
            data-testid="archive-runs-button"
          >
            <IconArchive className="h-4 w-4 sm:mr-2" />
            <span className="hidden sm:inline">Archive</span>
          </Button>
        )}
        {archiveDisabledReason && (
          <span id={archiveReasonId} className="max-w-48 text-xs text-muted-foreground">
            {archiveDisabledReason}
          </span>
        )}
      </div>
    </div>
  );
}
