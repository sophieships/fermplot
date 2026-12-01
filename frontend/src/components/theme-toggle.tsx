'use client';

import { IconDeviceDesktop, IconMoon, IconSun } from '@tabler/icons-react';
import { type Theme, useTheme } from '@/components/theme-provider';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';

export function ThemeToggle(): React.ReactElement {
  const { theme, setTheme } = useTheme();

  return (
    <div className="space-y-3">
      <Label className="text-sm font-medium">Theme</Label>
      <ToggleGroup
        type="single"
        value={theme}
        onValueChange={(value) => {
          const choice = THEME_CYCLE.find((option) => option === value);
          if (choice) setTheme(choice);
        }}
        className="grid w-full grid-cols-3"
      >
        <ToggleGroupItem
          value="light"
          aria-label="Light theme"
          className="flex flex-col gap-1 p-3 data-[state=on]:bg-accent"
        >
          <IconSun className="h-4 w-4" />
          <span className="text-xs">Light</span>
        </ToggleGroupItem>
        <ToggleGroupItem
          value="dark"
          aria-label="Dark theme"
          className="flex flex-col gap-1 p-3 data-[state=on]:bg-accent"
        >
          <IconMoon className="h-4 w-4" />
          <span className="text-xs">Dark</span>
        </ToggleGroupItem>
        <ToggleGroupItem
          value="system"
          aria-label="System theme"
          className="flex flex-col gap-1 p-3 data-[state=on]:bg-accent"
        >
          <IconDeviceDesktop className="h-4 w-4" />
          <span className="text-xs">System</span>
        </ToggleGroupItem>
      </ToggleGroup>
    </div>
  );
}

const THEME_CYCLE: readonly Theme[] = ['system', 'light', 'dark'];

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
