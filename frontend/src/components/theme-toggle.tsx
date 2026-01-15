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

export function ThemeToggleButton(): React.ReactElement {
  const { theme, setTheme } = useTheme();
  const mounted = useMounted();

  const icon =
    mounted && theme === 'dark' ? (
      <IconSun className="h-4 w-4" />
    ) : (
      <IconMoon className="h-4 w-4" />
    );

  function handleClick(): void {
    setTheme(theme === 'dark' ? 'light' : 'dark');
  }

  return (
    <Button variant="ghost" size="icon" onClick={handleClick}>
      {icon}
      <span className="sr-only">Toggle theme</span>
    </Button>
  );
}
