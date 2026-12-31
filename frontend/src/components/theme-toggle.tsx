import { IconDeviceDesktop, IconMoon, IconSun } from '@tabler/icons-react';
import { type Theme, useTheme } from '@/components/theme-provider';
import { Button } from '@/components/ui/button';

export const THEME_CYCLE: readonly Theme[] = ['system', 'light', 'dark'];

function nextTheme(current: Theme): Theme {
  return THEME_CYCLE[(THEME_CYCLE.indexOf(current) + 1) % THEME_CYCLE.length];
}

export function ThemeToggleButton(): React.ReactElement {
  const { theme: current, resolvedTheme, setTheme } = useTheme();
  const upcoming = nextTheme(current);
  // The icon reads `resolvedTheme`; reading `theme` lagged a click behind under System.
  const isDark = resolvedTheme === 'dark';

  return (
    <Button
      variant="ghost"
      size="icon"
      onClick={() => setTheme(upcoming)}
      aria-label={`Theme: ${current}. Switch to ${upcoming}`}
      title={`Theme: ${current}`}
    >
      {current === 'system' ? (
        <IconDeviceDesktop className="h-4 w-4" />
      ) : isDark ? (
        <IconMoon className="h-4 w-4" />
      ) : (
        <IconSun className="h-4 w-4" />
      )}
    </Button>
  );
}
