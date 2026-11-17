import type { ChartTheme } from '@/lib/chart-theme';

// Colour keywords, not the `--chart-*` tokens: tests need names they can assert on.
export const TEST_CHART_THEME: ChartTheme = {
  series: ['blue', 'green', 'magenta', 'olive', 'purple', 'teal', 'navy', 'maroon'],
  axis: 'slategray',
  grid: 'gainsboro',
  event: 'darkorange',
  foreground: 'black',
  card: 'white',
  mutedForeground: 'dimgray',
  border: 'lightgray',
  primary: 'darkcyan',
  primaryForeground: 'white',
  sans: 'sans-serif',
  mono: 'monospace',
};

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
  primary: 'mediumturquoise',
  primaryForeground: 'black',
  sans: 'sans-serif',
  mono: 'monospace',
};
