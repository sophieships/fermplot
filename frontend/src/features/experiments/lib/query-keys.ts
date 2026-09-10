import type { ExperimentsListParams } from '@/lib/api/endpoints/experiments';
import type { RunsListParams } from '@/lib/api/endpoints/runs';

export const experimentKeys = {
  list: (scopeKey: string, params: ExperimentsListParams) =>
    ['experiments', scopeKey, 'list', params] as const,
  detail: (scopeKey: string, experimentId: string | null | undefined) =>
    ['experiment', scopeKey, experimentId] as const,
  runs: (scopeKey: string, experimentId: string, params: RunsListParams) =>
    ['experiment', scopeKey, experimentId, 'runs', params] as const,
};
