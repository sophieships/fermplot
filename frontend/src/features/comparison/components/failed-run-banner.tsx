'use client';

import { IconAlertTriangle, IconRefresh } from '@tabler/icons-react';
import { Button } from '@/components/ui/button';
import { pluralize } from '@/lib/count-label';

interface FailedRunBannerProps {
  failed: readonly string[];
  plotted: number;
  total: number;
  onRetry: () => void;
}

export function FailedRunBanner({ failed, plotted, total, onRetry }: FailedRunBannerProps) {
  return (
    <div
      className="mt-3 flex items-center gap-2 rounded-md border border-error/40 bg-error-bg px-2.5 py-2 text-sm text-error"
      data-testid="failed-run-banner"
    >
      <IconAlertTriangle aria-hidden="true" className="size-4 shrink-0" />
      <span className="text-balance">
        {/* eslint-disable-next-line no-restricted-syntax -- names the runs that failed while the rest stay plotted. */}
        <b className="font-medium">{failed.join(', ')} did not load.</b>{' '}
        <span className="font-mono tabular-nums">{plotted}</span> of{' '}
        <span className="font-mono tabular-nums">{total}</span> runs are plotted; the rest read “not
        loaded” in the summary.
      </span>
      <span className="flex-1" />
      <Button variant="secondary" size="sm" className="shrink-0" onClick={onRetry}>
        <IconRefresh aria-hidden="true" />
        Retry {pluralize(failed.length, 'run')}
      </Button>
    </div>
  );
}
