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
  /** `--border`: the rule under a plot, which is chrome rather than a chart colour. */
  border: string;
  /** `--primary`: the linked cursor and its elapsed-time chip. Never a series. */
  primary: string;
  /** `--primary-foreground`: the text on that chip. */
  primaryForeground: string;
  /**
   * `--font-mono`: axis ticks and the cursor chip, which are figures.
   *
   * A custom property's `var()` references are substituted at computed-value time, so this
   * arrives as the family list next/font wrote — a string the canvas renderer can use, not
   * `var(--font-jetbrains-mono)`.
   */
  mono: string;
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
  border: 'silver',
  primary: 'teal',
  primaryForeground: 'white',
  mono: 'monospace',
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
    border: token(styles, '--border', UNSTYLED_CHART_THEME.border),
    primary: token(styles, '--primary', UNSTYLED_CHART_THEME.primary),
    primaryForeground: token(
      styles,
      '--primary-foreground',
      UNSTYLED_CHART_THEME.primaryForeground
    ),
    mono: token(styles, '--font-mono', UNSTYLED_CHART_THEME.mono),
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
    left.border === right.border &&
    left.primary === right.primary &&
    left.primaryForeground === right.primaryForeground &&
    left.mono === right.mono &&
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

/**
 * `color` at `alpha`, in a form zrender can paint.
 *
 * The tokens are the only source of colour (rule 5), but a phase band is the token at 4%
 * and `color-mix(...)` is CSS the canvas renderer cannot parse — it would be dropped and
 * the band would vanish, or worse, fall back to opaque. So the token's own value is
 * re-expressed as `rgba()`.
 *
 * Hex and `rgb()`/`rgba()` are what `globals.css` and `getComputedStyle` actually produce.
 * Anything else returns `transparent`: an unrecognised colour drawn at full strength would
 * be a solid block across the plot, and an invisible band is the safer failure.
 */
export function withAlpha(color: string, alpha: number): string {
  const hex = /^#([0-9a-f]{3,8})$/i.exec(color.trim());
  if (hex) {
    const digits = hex[1];
    const expand = digits.length <= 4 ? (i: number) => digits[i].repeat(2) : (i: number) => digits.slice(i * 2, i * 2 + 2);
    const [r, g, b] = [0, 1, 2].map((i) => Number.parseInt(expand(i), 16));
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }

  const rgb = /^rgba?\(([^)]+)\)$/i.exec(color.trim());
  if (rgb) {
    const [r, g, b] = rgb[1].split(/[\s,/]+/).filter(Boolean).slice(0, 3);
    if (r !== undefined && g !== undefined && b !== undefined) {
      return `rgba(${r}, ${g}, ${b}, ${alpha})`;
    }
  }

  return 'transparent';
}
