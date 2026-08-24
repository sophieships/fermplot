'use client';

import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { useWorkspaceRunFacets } from '@/features/dashboard/hooks/use-dashboard-data';
import { getApiErrorMessage } from '@/lib/error-utils';
import type { RunFacetField } from '@/lib/validation/runs.schema';

/** Buckets shown per facet; the API returns up to 50 count-descending, and a tail reads as noise. */
const MAX_BUCKETS = 5;

const FACETS = [
  { key: 'program', label: 'Program' },
  { key: 'site', label: 'Site' },
  { key: 'product', label: 'Product' },
] as const;

function FacetBars({ label, field }: { label: string; field: RunFacetField }): React.ReactElement {
  const buckets = field.buckets.slice(0, MAX_BUCKETS);
  // Bars are scaled against the largest bucket of their own facet: each facet fills its
  // width and the three are read column by column, never against each other. Taken with
  // Math.max rather than the first bucket, which is only the largest while the API keeps
  // sorting count-descending — an order the schema does not enforce.
  const largest = Math.max(0, ...buckets.map((bucket) => bucket.count));

  return (
    <div className="space-y-3">
      <h3 className="text-sm font-medium">{label}</h3>
      {buckets.length === 0 ? (
        <p className="text-sm text-muted-foreground">No {label.toLowerCase()} recorded</p>
      ) : (
        <ul className="space-y-2">
          {buckets.map((bucket) => (
            <li key={String(bucket.value)} className="space-y-1">
              <div className="flex items-baseline justify-between gap-2 text-sm">
                <span className="truncate">{bucket.value}</span>
                <span className="shrink-0 tabular-nums text-muted-foreground">{bucket.count}</span>
              </div>
              <div className="h-2 rounded-full bg-muted">
                <div
                  className="h-2 rounded-full bg-primary"
                  style={{ width: `${largest === 0 ? 0 : (bucket.count / largest) * 100}%` }}
                  data-testid="facet-bar"
                  aria-hidden="true"
                />
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** How the workspace's runs distribute across program, site, and product. */
export function FacetBreakdown(): React.ReactElement {
  // isPending, not isLoading: a paused query (offline) reports isLoading false while its
  // data is still undefined, and the success branch below dereferences that data.
  const { data, isPending, isError, error, refetch } = useWorkspaceRunFacets();

  let body: React.ReactNode;
  if (isError) {
    body = (
      <div className="space-y-3">
        <p className="text-sm font-medium">Run breakdown could not load.</p>
        <p className="text-sm text-muted-foreground">{getApiErrorMessage(error)}</p>
        <Button variant="outline" size="sm" onClick={() => void refetch()}>
          Try again
        </Button>
      </div>
    );
  } else if (isPending) {
    body = (
      <div className="grid gap-6 md:grid-cols-3">
        {FACETS.map((facet) => (
          <Skeleton key={facet.key} className="h-32 w-full" />
        ))}
      </div>
    );
  } else if (FACETS.every((facet) => data.facets[facet.key].buckets.length === 0)) {
    // One sentence, not three columns each saying "No program recorded" under a heading
    // for a dimension that has nothing in it. Three empty states side by side read as
    // three separate problems; there is one.
    body = (
      <p className="text-sm text-muted-foreground">
        No program, site, or product metadata on these runs yet — it arrives with the run metadata
        in an upload, and these breakdowns fill in on their own.
      </p>
    );
  } else {
    body = (
      <div className="grid gap-6 md:grid-cols-3">
        {FACETS.map((facet) => (
          <FacetBars key={facet.key} label={facet.label} field={data.facets[facet.key]} />
        ))}
      </div>
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Run breakdown</CardTitle>
        <CardDescription>Top programs, sites, and products across this workspace</CardDescription>
      </CardHeader>
      <CardContent>{body}</CardContent>
    </Card>
  );
}
