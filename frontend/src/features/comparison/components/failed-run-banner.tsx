'use client';

import { IconAlertTriangle, IconRefresh } from '@tabler/icons-react';
import { Button } from '@/components/ui/button';

interface FailedRunBannerProps {
  /** The names of the runs the response carried no series for. */
  failed: readonly string[];
  plotted: number;
  total: number;
  onRetry: () => void;
}

/**
 * A condition that spans every panel is a banner; a rendering fact is a footnote.
 *
 * That distinction is the whole reason this exists as its own component. The screen it
 * replaces put a "Series downsampled" card and a permanent Retry button above the charts —
 * decimation is something the server *did*, correctly, and saying so in a banner made the
 * loudest thing on the page a non-event. A run that did not load is the opposite: it
 * changes what every panel means, and the count says by how much.
 */
export function FailedRunBanner({ failed, plotted, total, onRetry }: FailedRunBannerProps) {
  return (
    <div
      className="mt-3 flex items-center gap-2 rounded-md border border-error/40 bg-error-bg px-2.5 py-2 text-sm text-error"
      data-testid="failed-run-banner"
    >
      <IconAlertTriangle aria-hidden="true" className="size-4 shrink-0" />
      <span className="text-balance">
        <b className="font-medium">
          {failed.join(', ')} did not load
          {failed.length === 1 ? '' : ' '}.
        </b>{' '}
        <span className="font-mono tabular-nums">{plotted}</span> of{' '}
        <span className="font-mono tabular-nums">{total}</span> runs are plotted; the rest read “not
        loaded” in the summary.
      </span>
      <span className="flex-1" />
      <Button variant="secondary" size="sm" className="shrink-0" onClick={onRetry}>
        <IconRefresh aria-hidden="true" />
        Retry {failed.length === 1 ? 'run' : 'runs'}
      </Button>
    </div>
  );
}
