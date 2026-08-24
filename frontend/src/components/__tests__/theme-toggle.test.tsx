import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ThemeToggleButton } from '../theme-toggle';

const themeMock = vi.hoisted(() => ({
  theme: 'system' as string,
  resolvedTheme: 'light' as string,
  setTheme: vi.fn(),
}));

vi.mock('next-themes', () => ({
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
    // The step the two-state toggle never had: System was unreachable once left.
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
    // The old icon read `theme`: with System resolving to dark it already showed a moon,
    // so the first click stored "dark" and changed nothing visible.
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
