'use client';

import { IconChartLine, IconDatabaseOff, IconFilterOff } from '@tabler/icons-react';
import { Link } from '@tanstack/react-router';
import { Button } from '@/components/ui/button';
import { useComparisonParams } from '../hooks/use-comparison-params';
import type { ComparisonEmptyState } from '../lib/comparison-empty-state';

const ICONS = {
  'no-data': IconDatabaseOff,
  filtered: IconFilterOff,
  'no-match': IconChartLine,
} as const;

export function ComparisonEmptyResult({ state }: { state: ComparisonEmptyState }) {
  const Icon = ICONS[state.kind];
  const { setAlignment } = useComparisonParams();

  return (
    <div
      className="flex min-h-[420px] flex-col items-center justify-center gap-4 px-6 py-10 text-center"
      data-testid="comparison-empty-state"
      data-empty-kind={state.kind}
    >
      <Icon className="h-10 w-10 text-muted-foreground opacity-40" aria-hidden />
      <div className="space-y-1.5">
        <p className="font-medium">{state.title}</p>
        {state.description ? (
          <p className="mx-auto max-w-lg text-sm text-muted-foreground">{state.description}</p>
        ) : null}
      </div>

      {state.causes.length > 0 && (
        <ul
          className="mx-auto w-full max-w-lg space-y-2 text-left"
          data-testid="comparison-empty-causes"
        >
          {state.causes.map((cause, index) => (
            <li
              key={`${cause.code}-${cause.runName ?? index}`}
              className="rounded-md border bg-muted/40 px-3 py-2 text-sm"
            >
              <span className="font-medium">{cause.label}</span>
              {cause.runName && <span className="text-muted-foreground"> · {cause.runName}</span>}
              <p className="text-muted-foreground">{cause.message}</p>
              {cause.hint && <p className="mt-1 text-xs text-foreground">{cause.hint}</p>}
            </li>
          ))}
        </ul>
      )}

      {state.offerElapsed && (
        <Button variant="outline" size="sm" onClick={() => setAlignment('elapsed')}>
          Use elapsed time
        </Button>
      )}

      {state.kind === 'no-data' && (
        <div className="flex flex-wrap items-center justify-center gap-2">
          <Button asChild variant="outline" size="sm">
            <Link to="/data-library">Open data library</Link>
          </Button>
          <Button asChild variant="outline" size="sm">
            <Link to="/upload">Upload data</Link>
          </Button>
        </div>
      )}
    </div>
  );
}
