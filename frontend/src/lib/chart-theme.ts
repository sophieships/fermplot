import { useEffect, useState } from 'react';

/**
 * The one palette source for every chart (rule 5 of `lib/chart-rules.ts`).
 *
 * Colours are design tokens, read from the document at runtime rather than
 * copied into TypeScript: `globals.css` is where `--chart-1..8` are chosen and
 * validated (the CVD/contrast run is recorded beside them), and a chart that
 * held its own hex list neither re-themed with `.dark` nor stayed in step when
 * the palette was re-picked. Option builders take a `ChartTheme` and are pure in
 * it, so a test can assert colour assignment without a stylesheet.
 */

/** Categorical slots, `--chart-1` .. `--chart-8`. */
export const CHART_SLOT_COUNT = 8;

export interface ChartTheme {
  /** The categorical slots in order; slot 0 is `--chart-1`. */
  series: readonly string[];
  /** `--chart-axis`: axis lines, ticks and axis names. */
  axis: string;
  /** `--chart-grid`: split lines, and the hairline around a tooltip. */
  grid: string;
  /** `--event`: run event markers, and nothing else on a chart. */
  event: string;
  /** `--foreground`: legend and tooltip text, which has to be readable, not quiet. */
  foreground: string;
  /** `--card`: the tooltip's own surface, and the export's background. */
  card: string;
  /** `--muted-foreground`: secondary text inside a tooltip. */
  mutedForeground: string;
}

/**
 * What a chart draws with when the tokens cannot be read: a document with no
 * stylesheet (a unit test's DOM) or no document at all (SSR).
 *
 * Deliberately CSS colour keywords rather than a second copy of the palette --
 * a copy is the thing rule 5 exists to prevent, and it would go stale silently
 * because nothing in the product would ever render it. These are legible and
 * obviously not the brand palette, so a chart that somehow shipped without
 * `globals.css` looks wrong rather than subtly off.
 */
export const UNSTYLED_CHART_THEME: ChartTheme = {
  series: ['blue', 'green', 'magenta', 'olive', 'purple', 'teal', 'navy', 'maroon'],
  axis: 'gray',
  grid: 'gainsboro',
  event: 'orange',
  foreground: 'black',
  card: 'white',
  mutedForeground: 'dimgray',
};

/**
 * Class that pins the light token values on one element (`globals.css`).
 *
 * The publication export is always light whatever the UI is set to, and the
 * light values live in the stylesheet, not here. An element carrying this class
 * matches the `:root` declaration block directly, so its own declarations win
 * over the dark values it would otherwise inherit from `.dark` on `<html>`.
 */
export const LIGHT_CHART_CLASS = 'chart-light';

function token(styles: CSSStyleDeclaration, name: string, fallback: string): string {
  const value = styles.getPropertyValue(name).trim();
  return value === '' ? fallback : value;
}

/**
 * Snapshot the chart tokens as they resolve on `element` (the document root by
 * default, which is where `:root` and `.dark` put them).
 */
export function readChartTheme(element?: Element | null): ChartTheme {
  const target = element ?? (typeof document === 'undefined' ? null : document.documentElement);
  if (!target || typeof window === 'undefined') return UNSTYLED_CHART_THEME;

  const styles = window.getComputedStyle(target);
  return {
    series: Array.from({ length: CHART_SLOT_COUNT }, (_, slot) =>
      token(styles, `--chart-${slot + 1}`, UNSTYLED_CHART_THEME.series[slot])
    ),
    axis: token(styles, '--chart-axis', UNSTYLED_CHART_THEME.axis),
    grid: token(styles, '--chart-grid', UNSTYLED_CHART_THEME.grid),
    event: token(styles, '--event', UNSTYLED_CHART_THEME.event),
    foreground: token(styles, '--foreground', UNSTYLED_CHART_THEME.foreground),
    card: token(styles, '--card', UNSTYLED_CHART_THEME.card),
    mutedForeground: token(styles, '--muted-foreground', UNSTYLED_CHART_THEME.mutedForeground),
  };
}

/**
 * The light palette, read through a throwaway element carrying
 * {@link LIGHT_CHART_CLASS}.
 *
 * For the export, which is a figure in a report rather than a view of the app:
 * a dark-theme figure pasted into a document is unreadable, so it is built from
 * the light tokens even while the UI is dark.
 */
export function lightChartTheme(): ChartTheme {
  if (typeof document === 'undefined') return UNSTYLED_CHART_THEME;

  const probe = document.createElement('div');
  probe.className = LIGHT_CHART_CLASS;
  probe.style.display = 'none';
  document.body.appendChild(probe);
  try {
    return readChartTheme(probe);
  } finally {
    probe.remove();
  }
}

/**
 * Whether two snapshots would draw the same chart.
 *
 * A fresh read is a fresh object, and handing one to a chart costs a rebuild:
 * `echarts-for-react` is given `notMerge`, which resets the user's zoom. So the
 * hook keeps the previous snapshot unless a value actually moved.
 */
export function chartThemeEquals(left: ChartTheme, right: ChartTheme): boolean {
  return (
    left.axis === right.axis &&
    left.grid === right.grid &&
    left.event === right.event &&
    left.foreground === right.foreground &&
    left.card === right.card &&
    left.mutedForeground === right.mutedForeground &&
    left.series.length === right.series.length &&
    left.series.every((color, slot) => color === right.series[slot])
  );
}

/**
 * The chart tokens for the theme currently on screen.
 *
 * Read during the first client render rather than in an effect, so a chart's
 * first paint is already in the right palette, and re-read whenever the document
 * element's attributes change -- which is what a theme toggle is.
 *
 * Watching the DOM rather than next-themes' `resolvedTheme`: the provider writes
 * the class in an effect of its own, and a child's effect runs *before* its
 * parent's, so a hook that re-read on `resolvedTheme` read the tokens of the
 * theme being left. Measured, that left every chart a toggle behind -- light
 * gridlines on the dark canvas, the light foreground on the dark legend -- until
 * the page was reloaded. The tokens live on the document, so the document is
 * what to watch.
 */
export function useChartTheme(): ChartTheme {
  const [chartTheme, setChartTheme] = useState<ChartTheme>(() => readChartTheme());

  useEffect(() => {
    const sync = () => {
      const next = readChartTheme();
      // A rebuild costs the user their zoom (`notMerge`), so an unchanged read
      // stays the same object.
      setChartTheme((previous) => (chartThemeEquals(previous, next) ? previous : next));
    };

    // The class may already have been written between the first render's read
    // and this effect.
    sync();

    const observer = new MutationObserver(sync);
    observer.observe(document.documentElement, {
      attributes: true,
      // `class` is how next-themes marks dark; the others are what a different
      // theme mechanism would write, and an inline custom property is how a test
      // sets one.
      attributeFilter: ['class', 'style', 'data-theme'],
    });
    return () => observer.disconnect();
  }, []);

  return chartTheme;
}
