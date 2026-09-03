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
 * Settings dialog, owned by the modal registry: a Dialog inside the sidebar tree opened
 * as a second modal layer (see KeyboardShortcutsProvider).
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
