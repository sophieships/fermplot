/**
 * The run detail tab set, and the only way `?tab=` is read.
 *
 * Lives outside the components so the page (which writes the parameter) and the tab strip
 * (which renders the set) cannot disagree about which names exist.
 */

/** Order is the rendered tab order. */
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

/**
 * The tab named in `?tab=`, or the default for anything else.
 *
 * `find`, not `includes(value as RunTab)`: casting the argument would assert the very thing
 * this function exists to check.
 */
export function parseRunTab(value: string | null): RunTab {
  return RUN_TABS.find((tab) => tab === value) ?? DEFAULT_RUN_TAB;
}
