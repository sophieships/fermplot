"use client"

import * as React from "react"
import { useTheme } from "next-themes"
import { IconMoon, IconSun, IconDeviceDesktop } from "@tabler/icons-react"
import { Button } from "@/components/ui/button"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { Label } from "@/components/ui/label"

export function ThemeToggle() {
  const { theme, setTheme } = useTheme()
  const [mounted, setMounted] = React.useState(false)

  // useEffect only runs on the client, so now we can safely show the UI
  React.useEffect(() => {
    setMounted(true)
  }, [])

  if (!mounted) {
    return null
  }

  return (
    <div className="space-y-3">
      <Label className="text-sm font-medium">Theme</Label>
      <ToggleGroup
        type="single"
        value={theme}
        onValueChange={(value) => {
          if (value) setTheme(value)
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
  )
}

export function ThemeToggleButton() {
  const { theme, setTheme } = useTheme()
  const [mounted, setMounted] = React.useState(false)

  React.useEffect(() => {
    setMounted(true)
  }, [])

  if (!mounted) {
    return (
      <Button variant="ghost" size="icon">
        <IconSun className="h-4 w-4" />
      </Button>
    )
  }

  const toggleTheme = () => {
    setTheme(theme === "dark" ? "light" : "dark")
  }

  return (
    <Button variant="ghost" size="icon" onClick={toggleTheme}>
      {theme === "dark" ? (
        <IconSun className="h-4 w-4" />
      ) : (
        <IconMoon className="h-4 w-4" />
      )}
      <span className="sr-only">Toggle theme</span>
    </Button>
  )
} 