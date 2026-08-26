'use client';

import { useMemo, useState } from 'react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import type { RunComparisonResponse } from '@/lib/validation/runs.schema';
import { type ComparisonWarningGroup, groupComparisonWarnings } from '../lib/comparison-warnings';

/**
 * The backend's warnings, one card per code.
 *
 * Lifted out of the view unchanged: what the design does with these is move them out of
 * the happy path, and that is a decision about *where* they render, not about what they
 * say.
 */

function ComparisonWarningCard({ group }: { group: ComparisonWarningGroup }) {
  const [open, setOpen] = useState(false);

  return (
    <Alert
      // Decimation is information -- the server kept the extrema and said so --
      // while every other code reports something the data itself is missing.
      variant={group.code === 'series_downsampled' ? 'info' : 'warning'}
      className="px-3 py-2"
      data-testid={`comparison-warning-${group.code}`}
      data-warning-count={group.count}
    >
      <AlertTitle>{group.label}</AlertTitle>
      <AlertDescription className="block">{group.summary}</AlertDescription>
      {group.details.length > 0 && (
        <Collapsible open={open} onOpenChange={setOpen} className="col-start-2">
          <CollapsibleTrigger className="mt-1 inline-flex items-center gap-1 text-xs font-medium underline underline-offset-2 hover:no-underline">
            {open ? 'Hide details' : 'Show details'}
          </CollapsibleTrigger>
          <CollapsibleContent>
            <ul
              className="mt-2 max-h-48 list-disc space-y-1 overflow-y-auto pl-4 text-xs"
              data-testid={`comparison-warning-details-${group.code}`}
            >
              {group.details.map((detail, index) => (
                // Messages repeat across runs, so position is the only stable key.
                <li key={`${group.code}-${index}`}>{detail}</li>
              ))}
            </ul>
          </CollapsibleContent>
        </Collapsible>
      )}
    </Alert>
  );
}

export function ComparisonWarnings({
  comparison,
  runNames,
}: {
  comparison: RunComparisonResponse;
  runNames: ReadonlyMap<string, string>;
}) {
  const groups = useMemo(
    () => groupComparisonWarnings(comparison, runNames),
    [comparison, runNames]
  );
  if (groups.length === 0) return null;

  return (
    <div className="space-y-2" data-testid="comparison-warnings">
      {groups.map((group) => (
        <ComparisonWarningCard key={group.code} group={group} />
      ))}
    </div>
  );
}
