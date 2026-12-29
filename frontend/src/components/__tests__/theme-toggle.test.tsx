import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { type Theme, ThemeProvider } from '../theme-provider';
import { ThemeToggleButton } from '../theme-toggle';

function renderToggle(theme: Theme) {
  return render(
    <ThemeProvider defaultTheme={theme}>
      <ThemeToggleButton />
    </ThemeProvider>
  );
}

function button(): HTMLElement {
  return screen.getByRole('button');
}

describe('ThemeToggleButton', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it.each([
    ['system', 'light'],
    ['light', 'dark'],
    ['dark', 'system'],
  ] as const)('advances %s to %s', async (from, to) => {
    renderToggle(from);

    await userEvent.click(button());

    expect(button()).toHaveAttribute('title', `Theme: ${to}`);
    expect(localStorage.setItem).toHaveBeenCalledWith('theme', to);
  });

  it('names the current setting and the next one', () => {
    renderToggle('light');

    expect(button()).toHaveAccessibleName('Theme: light. Switch to dark');
  });

  it('shows what is on screen, not the stored choice, once the setting is explicit', () => {
    const { container, unmount } = renderToggle('dark');
    expect(container.querySelector('.tabler-icon-moon')).not.toBeNull();
    expect(document.documentElement).toHaveClass('dark');
    unmount();

    const light = renderToggle('light');
    expect(light.container.querySelector('.tabler-icon-sun')).not.toBeNull();
    expect(document.documentElement).toHaveClass('light');
  });
});
