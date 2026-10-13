import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  CHART_SLOT_COUNT,
  type ChartTheme,
  LIGHT_CHART_CLASS,
  lightChartTheme,
  readChartTheme,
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

  it('draws in distinct, valid colours when the stylesheet is missing', () => {
    const theme = readChartTheme();
    const colours = [
      ...theme.series,
      theme.axis,
      theme.grid,
      theme.event,
      theme.foreground,
      theme.card,
      theme.mutedForeground,
      theme.border,
      theme.primary,
      theme.primaryForeground,
    ];

    const swatch = document.createElement('div');
    for (const colour of colours) {
      swatch.style.color = '';
      swatch.style.color = colour;
      expect(swatch.style.color, colour).toBe(colour);
    }
    expect(new Set(theme.series).size).toBe(CHART_SLOT_COUNT);
    expect(theme.foreground).not.toBe(theme.card);
    expect(theme.primaryForeground).not.toBe(theme.primary);
    expect(theme.mono).not.toBe('');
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
  // happy-dom resolves no stylesheet and does not inherit custom properties, so the values
  // read here are the fallbacks; the assertion is on the class and the connection.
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
      lightChartTheme();
    } finally {
      spy.mockRestore();
    }

    expect(probeWasConnected).toBe(true);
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
    expect(withAlpha('#db7028', 0.04)).toBe('rgba(219, 112, 40, 0.04)');
  });

  it('expands the short hex form', () => {
    expect(withAlpha('#abc', 0.5)).toBe('rgba(170, 187, 204, 0.5)');
  });

  it('takes the channels out of an rgb() computed value', () => {
    expect(withAlpha('rgb(42, 120, 214)', 0.04)).toBe('rgba(42, 120, 214, 0.04)');
  });

  it('drops a colour it cannot take apart rather than painting it solid', () => {
    expect(withAlpha('darkorange', 0.04)).toBe('transparent');
  });
});
