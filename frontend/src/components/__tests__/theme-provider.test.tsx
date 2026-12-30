import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ThemeProvider, useTheme } from '../theme-provider';

const stored = new Map<string, string>();

function Probe() {
  const { theme, resolvedTheme, setTheme } = useTheme();
  return (
    <>
      <p>{`${theme} ${resolvedTheme}`}</p>
      <button type="button" onClick={() => setTheme('light')}>
        Light
      </button>
    </>
  );
}

function renderTheme() {
  return render(
    <ThemeProvider>
      <Probe />
    </ThemeProvider>
  );
}

function prefersDark(matches: boolean) {
  vi.mocked(window.matchMedia).mockImplementation((query: string) => ({
    matches,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  }));
}

describe('ThemeProvider', () => {
  beforeEach(() => {
    stored.clear();
    vi.mocked(localStorage.getItem).mockImplementation((key) => stored.get(key) ?? null);
    vi.mocked(localStorage.setItem).mockImplementation((key, value) => stored.set(key, value));
    prefersDark(false);
  });

  it('follows the system preference until a choice is stored', () => {
    prefersDark(true);
    renderTheme();

    expect(screen.getByText('system dark')).toBeInTheDocument();
    expect(document.documentElement).toHaveClass('dark');
    expect(document.documentElement.style.colorScheme).toBe('dark');
  });

  it('applies a stored choice and keeps a new one for the next visit', async () => {
    stored.set('theme', 'dark');
    renderTheme();
    expect(screen.getByText('dark dark')).toBeInTheDocument();
    expect(document.documentElement).toHaveClass('dark');

    await userEvent.click(screen.getByRole('button', { name: 'Light' }));
    expect(document.documentElement).toHaveClass('light');
    expect(document.documentElement).not.toHaveClass('dark');
    cleanup();

    renderTheme();
    expect(screen.getByText('light light')).toBeInTheDocument();
  });

  it('ignores a stored value that is not a theme', () => {
    stored.set('theme', 'sepia');
    renderTheme();

    expect(screen.getByText('system light')).toBeInTheDocument();
  });
});
