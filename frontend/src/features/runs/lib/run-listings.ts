import type { QueryClient } from '@tanstack/react-query';

// The default staleTime is five minutes and a remount does not refetch, so without this these
// listings keep a renamed run's old name or an archived run's row.
export function invalidateRunListings(client: QueryClient, scopeKey: string): void {
  const keys = [
    ['experiment', scopeKey],
    ['experiments', scopeKey],
    ['dashboard', scopeKey],
    ['analytics', scopeKey, 'runs'],
    ['binding-runs', scopeKey],
    ['study-run-choices', scopeKey],
    ['artifact-form-runs', scopeKey],
    ['artifact-form-run-search', scopeKey],
    ['palette', scopeKey],
    ['run-facets', scopeKey],
    ['seed-train', scopeKey],
    ['agent-credential-runs', scopeKey],
  ];
  for (const queryKey of keys) void client.invalidateQueries({ queryKey });
}
