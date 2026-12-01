import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ThemeToggleButton } from '../theme-toggle';

const themeMock = vi.hoisted(() => ({
  theme: 'system' as string,
  resolvedTheme: 'light' as string,
  setTheme: vi.fn(),
}));

vi.mock('@/components/theme-provider', () => ({
  useTheme: () => themeMock,
}));

function button(): HTMLElement {
  return screen.getByRole('button');
}

describe('ThemeToggleButton', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    themeMock.theme = 'system';
    themeMock.resolvedTheme = 'light';
  });

  it.each([
    ['system', 'light'],
    ['light', 'dark'],
    ['dark', 'system'],
  ])('advances %s to %s', async (from, to) => {
    themeMock.theme = from;
    themeMock.resolvedTheme = from === 'dark' ? 'dark' : 'light';
    render(<ThemeToggleButton />);

    await userEvent.click(button());

    expect(themeMock.setTheme).toHaveBeenCalledWith(to);
  });

  it('names the current setting and the next one', async () => {
    themeMock.theme = 'light';
    render(<ThemeToggleButton />);

    expect(button()).toHaveAccessibleName('Theme: light. Switch to dark');
  });

  it('shows what is on screen, not the stored choice, once the setting is explicit', () => {
    themeMock.theme = 'dark';
    themeMock.resolvedTheme = 'dark';
    const { container, unmount } = render(<ThemeToggleButton />);
    expect(container.querySelector('.tabler-icon-moon')).not.toBeNull();
    unmount();

    themeMock.theme = 'light';
    themeMock.resolvedTheme = 'light';
    const light = render(<ThemeToggleButton />);
    expect(light.container.querySelector('.tabler-icon-sun')).not.toBeNull();
  });
});
