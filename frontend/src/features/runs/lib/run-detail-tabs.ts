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

export const DEFAULT_RUN_TAB: RunTab = 'overview';

export function parseRunTab(value: string | null): RunTab {
  return RUN_TABS.find((tab) => tab === value) ?? DEFAULT_RUN_TAB;
}
