import type { ChartTheme } from '@/lib/chart-theme';

/**
 * A `ChartTheme` for tests, in CSS colour keywords.
 *
 * Deliberately not a copy of the `--chart-*` values: the option builders are
 * pure in the theme they are handed, so what a test needs is colours it can
 * tell apart and name in an assertion, not the palette. Copying the tokens here
 * would create the second palette that `lib/chart-theme.ts` exists to prevent,
 * and it would go stale the moment one is re-picked.
 */
export const TEST_CHART_THEME: ChartTheme = {
  series: ['blue', 'green', 'magenta', 'olive', 'purple', 'teal', 'navy', 'maroon'],
  axis: 'slategray',
  grid: 'gainsboro',
  event: 'darkorange',
  foreground: 'black',
  card: 'white',
  mutedForeground: 'dimgray',
  border: 'lightgray',
  // Hex, unlike the rest: the phase band is this token at 4%, and `withAlpha` only
  // re-expresses colours a stylesheet actually produces.
  primary: '#1d6b62',
  primaryForeground: 'white',
  mono: 'monospace',
};

/** A second theme, so "re-themed" can be asserted as "not the first one". */
export const TEST_DARK_CHART_THEME: ChartTheme = {
  series: [
    'skyblue',
    'lightgreen',
    'violet',
    'khaki',
    'plum',
    'aquamarine',
    'cornflowerblue',
    'salmon',
  ],
  axis: 'lightslategray',
  grid: 'darkslategray',
  event: 'coral',
  foreground: 'white',
  card: 'black',
  mutedForeground: 'silver',
  border: 'dimgray',
  primary: '#4fb3a0',
  primaryForeground: 'black',
  mono: 'monospace',
};
