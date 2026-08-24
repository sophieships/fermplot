'use client';

import { useKeyboardShortcuts } from '@/components/keyboard-shortcuts-provider';
import { ThemeToggle } from '@/components/theme-toggle';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';

/**
 * Settings, opened from the sidebar.
 *
 * Owns its own Dialog through the shared modal registry rather than being handed to a
 * `<Dialog>` in the sidebar: a dialog rendered inside the sidebar tree opened as a second
 * modal layer alongside help and the palette, and only one of them can hold the body's
 * `pointer-events` at a time.
 */
export function SettingsModal(): React.ReactElement {
  const { isModalOpen, closeModal } = useKeyboardShortcuts();

  return (
    <Dialog open={isModalOpen('settings')} onOpenChange={(open) => !open && closeModal('settings')}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Settings</DialogTitle>
          <DialogDescription>Preferences for this browser.</DialogDescription>
        </DialogHeader>
        <ThemeToggle />
      </DialogContent>
    </Dialog>
  );
}
