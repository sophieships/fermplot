'use client';

import { IconDeviceDesktop, IconMoon, IconSun } from '@tabler/icons-react';
import { useTheme } from 'next-themes';
import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';

function useMounted(): boolean {
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  return mounted;
}

export function ThemeToggle(): React.ReactElement | null {
  const { theme, setTheme } = useTheme();
  const mounted = useMounted();

  if (!mounted) {
    return null;
  }

  return (
    <div className="space-y-3">
      <Label className="text-sm font-medium">Theme</Label>
      <ToggleGroup
        type="single"
        value={theme}
        onValueChange={(value) => {
          if (value) setTheme(value);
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

/** system -> light -> dark -> system. `theme` is the stored choice, so it is what cycles. */
const THEME_CYCLE = ['system', 'light', 'dark'] as const;

type ThemeChoice = (typeof THEME_CYCLE)[number];

const THEME_LABELS: Record<ThemeChoice, string> = {
  system: 'system',
  light: 'light',
  dark: 'dark',
};

function asThemeChoice(value: string | undefined): ThemeChoice {
  return THEME_CYCLE.find((choice) => choice === value) ?? 'system';
}

function nextTheme(current: ThemeChoice): ThemeChoice {
  return THEME_CYCLE[(THEME_CYCLE.indexOf(current) + 1) % THEME_CYCLE.length];
}

export function ThemeToggleButton(): React.ReactElement {
  const { theme, resolvedTheme, setTheme } = useTheme();
  const mounted = useMounted();

  // Three states, not two: the old toggle wrote only "light" or "dark", so the first
  // click left System behind for good. The icon reads `resolvedTheme` -- what is
  // actually on screen -- rather than the stored choice, which is why it used to lag a
  // click behind: with System resolving to dark the moon was already showing, and
  // clicking it stored "dark" for the same appearance and no visible response.
  const current = mounted ? asThemeChoice(theme) : 'system';
  const upcoming = nextTheme(current);
  const isDark = mounted && resolvedTheme === 'dark';

  return (
    <Button
      variant="ghost"
      size="icon"
      // A cycle rather than a menu: a header affordance used often and configured
      // rarely, with the explicit three-way picker one click away in Settings.
      onClick={() => setTheme(upcoming)}
      aria-label={`Theme: ${THEME_LABELS[current]}. Switch to ${THEME_LABELS[upcoming]}`}
      title={`Theme: ${THEME_LABELS[current]}`}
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
