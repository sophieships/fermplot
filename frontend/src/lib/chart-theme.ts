import { useCallback, useEffect, useState } from 'react';

// Chart colours are read from the `globals.css` tokens at runtime (rule 5 of
// `lib/chart-rules.ts`); a hex copy here would not re-theme with `.dark`.
export const CHART_SLOT_COUNT = 8;

export interface ChartTheme {
  series: readonly string[];
  axis: string;
  grid: string;
  event: string;
  foreground: string;
  card: string;
  mutedForeground: string;
  border: string;
  primary: string;
  primaryForeground: string;
  sans: string;
  mono: string;
}

/**
 * Fallback when the tokens cannot be read (no stylesheet, or SSR). Colour keywords, not a
 * copy of the palette: a copy would go stale unnoticed because nothing renders it.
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
  sans: 'sans-serif',
  mono: 'monospace',
};

/** Pins the light token values on one element (`globals.css`); the export renders light whatever the UI theme. */
export const LIGHT_CHART_CLASS = 'chart-light';

function token(styles: CSSStyleDeclaration, name: string, fallback: string): string {
  const value = styles.getPropertyValue(name).trim();
  return value === '' ? fallback : value;
}

/** Snapshot the chart tokens as they resolve on `element` (the document root by default). */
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
    sans: token(styles, '--font-sans', UNSTYLED_CHART_THEME.sans),
    mono: token(styles, '--font-mono', UNSTYLED_CHART_THEME.mono),
  };
}

/** The light palette, read through a throwaway element carrying {@link LIGHT_CHART_CLASS}. */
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

/** Whether two snapshots would draw the same chart. */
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
    left.sans === right.sans &&
    left.mono === right.mono &&
    left.series.length === right.series.length &&
    left.series.every((color, slot) => color === right.series[slot])
  );
}

/**
 * The chart tokens for the theme on screen.
 *
 * Watches the document, not `useTheme().resolvedTheme`: the provider writes the class in
 * its own effect, which runs after a child's, so re-reading on `resolvedTheme` returns the
 * tokens of the theme being left and every chart lags one toggle behind.
 */
export function useChartTheme(): ChartTheme {
  const [chartTheme, setChartTheme] = useState<ChartTheme>(() => readChartTheme());

  useEffect(() => {
    const sync = () => {
      const next = readChartTheme();
      // Same object when unchanged: a new one is a `notMerge` rebuild, which resets zoom.
      setChartTheme((previous) => (chartThemeEquals(previous, next) ? previous : next));
    };

    // The class may already have changed between the first render's read and this effect.
    sync();

    const observer = new MutationObserver(sync);
    observer.observe(document.documentElement, {
      attributes: true,
      // `class` is the theme provider's mark; `style` is how a test sets an inline token.
      attributeFilter: ['class', 'style', 'data-theme'],
    });
    return () => observer.disconnect();
  }, []);

  return chartTheme;
}

export function useSlotColor(): (slot: number) => string {
  const theme = useChartTheme();
  return useCallback((slot: number) => theme.series[slot % theme.series.length], [theme]);
}

/**
 * `color` at `alpha` as `rgba()`: the canvas renderer cannot parse `color-mix()`, so a band
 * built that way is dropped. Unrecognised input returns `transparent` rather than an opaque block.
 */
export function withAlpha(color: string, alpha: number): string {
  const rgb = rgbOf(color);
  return rgb ? `rgba(${rgb.join(', ')}, ${alpha})` : 'transparent';
}

function rgbOf(color: string): [number, number, number] | null {
  const hex = /^#([0-9a-f]{3,8})$/i.exec(color.trim());
  if (hex) {
    const digits = hex[1];
    const expand =
      digits.length <= 4
        ? (i: number) => digits[i].repeat(2)
        : (i: number) => digits.slice(i * 2, i * 2 + 2);
    const [r, g, b] = [0, 1, 2].map((i) => Number.parseInt(expand(i), 16));
    return [r, g, b];
  }

  const rgb = /^rgba?\(([^)]+)\)$/i.exec(color.trim());
  if (rgb) {
    const [r, g, b] = rgb[1]
      .split(/[\s,/]+/)
      .filter(Boolean)
      .slice(0, 3)
      .map(Number);
    if ([r, g, b].every(Number.isFinite)) return [r, g, b];
  }
  return null;
}

function luminance([r, g, b]: readonly number[]): number {
  const [lr, lg, lb] = [r, g, b].map((channel) => {
    const c = channel / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * lr + 0.7152 * lg + 0.0722 * lb;
}

function contrast(a: readonly number[], b: readonly number[]): number {
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (light + 0.05) / (dark + 0.05);
}

const SMALL_TEXT_CONTRAST = 4.5;

/**
 * `color` darkened or lightened just enough to read as small text on `background` (WCAG AA,
 * 4.5:1), keeping its hue. Input either function cannot parse comes back unchanged.
 */
export function readableOn(color: string, background: string): string {
  const ink = rgbOf(color);
  const ground = rgbOf(background);
  if (!ink || !ground) return color;
  const toward = luminance(ground) > 0.18 ? 0 : 255;
  for (let step = 0; step <= 20; step += 1) {
    const mixed = ink.map((channel) => Math.round(channel + ((toward - channel) * step) / 20));
    if (contrast(mixed, ground) >= SMALL_TEXT_CONTRAST) {
      return step === 0 ? color : `#${mixed.map((c) => c.toString(16).padStart(2, '0')).join('')}`;
    }
  }
  return color;
}
