import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  CHART_SLOT_COUNT,
  type ChartTheme,
  LIGHT_CHART_CLASS,
  lightChartTheme,
  readChartTheme,
  UNSTYLED_CHART_THEME,
  withAlpha,
  useChartTheme,
} from '../chart-theme';

/** happy-dom loads no stylesheet, so the tokens are set the way `:root` would. */
function setTokens(values: Record<string, string>): void {
  for (const [name, value] of Object.entries(values)) {
    document.documentElement.style.setProperty(name, value);
  }
}

const LIGHT_TOKENS = {
  '--chart-1': 'rgb(42, 120, 214)',
  '--chart-8': 'rgb(227, 73, 72)',
  '--chart-axis': 'rgb(100, 112, 122)',
  '--chart-grid': 'rgb(227, 234, 236)',
  '--event': 'rgb(219, 112, 40)',
  '--foreground': 'rgb(40, 55, 73)',
  '--card': 'rgb(255, 255, 255)',
  '--muted-foreground': 'rgb(87, 100, 111)',
};

afterEach(() => {
  document.documentElement.removeAttribute('style');
  document.documentElement.className = '';
});

describe('readChartTheme', () => {
  it('reads every chart token off the document root', () => {
    setTokens(LIGHT_TOKENS);
    const theme = readChartTheme();

    expect(theme.series).toHaveLength(CHART_SLOT_COUNT);
    expect(theme.series[0]).toBe(LIGHT_TOKENS['--chart-1']);
    expect(theme.series[CHART_SLOT_COUNT - 1]).toBe(LIGHT_TOKENS['--chart-8']);
    expect(theme).toMatchObject({
      axis: LIGHT_TOKENS['--chart-axis'],
      grid: LIGHT_TOKENS['--chart-grid'],
      event: LIGHT_TOKENS['--event'],
      foreground: LIGHT_TOKENS['--foreground'],
      card: LIGHT_TOKENS['--card'],
      mutedForeground: LIGHT_TOKENS['--muted-foreground'],
    });
  });

  // Colours the browser hands back as `rgb(...)` rather than the authored hex
  // are passed through untouched; ECharts parses either.
  it('passes a computed colour through in whatever notation it arrives in', () => {
    setTokens({ '--chart-1': 'rgb(42, 120, 214)' });

    expect(readChartTheme().series[0]).toBe('rgb(42, 120, 214)');
  });

  it('falls back to the unstyled palette when the stylesheet is missing', () => {
    expect(readChartTheme()).toEqual(UNSTYLED_CHART_THEME);
  });

  it('reads a nominated element rather than the root', () => {
    const element = document.createElement('div');
    element.style.setProperty('--chart-axis', 'rgb(1, 2, 3)');
    document.body.appendChild(element);

    expect(readChartTheme(element).axis).toBe('rgb(1, 2, 3)');
    element.remove();
  });
});

describe('lightChartTheme', () => {
  // What makes the light values win in the browser is the class matching the
  // `:root, .chart-light` block on an element that is in the document, so that
  // is what is asserted: happy-dom resolves no stylesheet and does not inherit
  // custom properties, so the values it hands back here are the fallback ones
  // and prove nothing about the palette.
  it('reads a connected element carrying the light class', () => {
    setTokens(LIGHT_TOKENS);
    const original = window.getComputedStyle.bind(window);
    let probeWasConnected = false;
    const spy = vi
      .spyOn(window, 'getComputedStyle')
      .mockImplementation((element: Element, pseudo?: string | null) => {
        if ((element as HTMLElement).className === LIGHT_CHART_CLASS) {
          probeWasConnected = element.isConnected;
        }
        return original(element, pseudo);
      });

    try {
      expect(lightChartTheme()).toEqual(UNSTYLED_CHART_THEME);
    } finally {
      spy.mockRestore();
    }

    expect(probeWasConnected).toBe(true);
    // ...and taken back out again, whatever the read did.
    expect(document.querySelector(`.${LIGHT_CHART_CLASS}`)).toBeNull();
  });
});

function ThemeProbe() {
  const theme: ChartTheme = useChartTheme();
  return <span data-testid="axis">{theme.axis}</span>;
}

describe('useChartTheme', () => {
  it('has the tokens on the first render, without waiting for an effect', () => {
    setTokens(LIGHT_TOKENS);
    render(<ThemeProbe />);

    expect(screen.getByTestId('axis')).toHaveTextContent(LIGHT_TOKENS['--chart-axis']);
  });

  // The toggle swaps the values behind the same variables and nothing re-mounts,
  // so the re-read is what recolours a chart. It hangs off the document rather
  // than next-themes' `resolvedTheme`: the provider writes the class in an
  // effect of its own, which runs *after* this hook's, so reading on the theme
  // name read the theme being left and left every chart a toggle behind.
  it('re-reads the tokens when the document theme changes', async () => {
    setTokens(LIGHT_TOKENS);
    render(<ThemeProbe />);

    setTokens({ '--chart-axis': 'rgb(143, 160, 173)' });
    document.documentElement.className = 'dark';

    await waitFor(() => {
      expect(screen.getByTestId('axis')).toHaveTextContent('rgb(143, 160, 173)');
    });
  });
});

describe('withAlpha', () => {
  it('re-expresses a hex token as rgba the canvas renderer can paint', () => {
    // `color-mix(in srgb, var(--event) 4%, transparent)` is CSS zrender does not parse; a
    // dropped colour is a phase band that never appears.
    expect(withAlpha('#db7028', 0.04)).toBe('rgba(219, 112, 40, 0.04)');
  });

  it('expands the short hex form', () => {
    expect(withAlpha('#abc', 0.5)).toBe('rgba(170, 187, 204, 0.5)');
  });

  it('takes the channels out of an rgb() computed value', () => {
    // `getComputedStyle` hands back `rgb(...)` in every browser, whatever the stylesheet
    // wrote.
    expect(withAlpha('rgb(42, 120, 214)', 0.04)).toBe('rgba(42, 120, 214, 0.04)');
  });

  it('drops a colour it cannot take apart rather than painting it solid', () => {
    // A 4% band drawn at full strength is an orange block across the plot. Invisible is
    // the safer failure, and it is what the unstyled fallback theme gets.
    expect(withAlpha('darkorange', 0.04)).toBe('transparent');
  });
});
