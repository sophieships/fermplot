import type { RunDetail } from '@/lib/validation/runs.schema';

export const RUN_TABS = [
  'overview',
  'data',
  'analysis',
  'assays',
  'quality',
  'mappings',
  'events',
] as const;

export type RunTab = (typeof RUN_TABS)[number];

export function parseRunTab(value: string | null): RunTab | null {
  return RUN_TABS.find((tab) => tab === value) ?? null;
}

export function landingRunTab(run: Pick<RunDetail, 'has_curated_generation'>): RunTab {
  return run.has_curated_generation ? 'data' : 'overview';
}
