'use client';

import { Fragment, useMemo } from 'react';

import { useKeyboardShortcuts } from '@/components/keyboard-shortcuts-provider';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Separator } from '@/components/ui/separator';
import type { ShortcutCategory } from '@/lib/keyboard-shortcuts';
import { formatShortcutKey } from '@/lib/keyboard-shortcuts';

const CATEGORY_LABELS: Record<ShortcutCategory, string> = {
  navigation: 'Navigation',
  actions: 'Actions',
  modals: 'Modals',
};

const CATEGORY_ORDER: ShortcutCategory[] = ['navigation', 'actions', 'modals'];

export function KeyboardShortcutsModal() {
  const { shortcuts, isModalOpen, closeModal, isMac } = useKeyboardShortcuts();

  const shortcutsByCategory = useMemo(() => {
    const grouped: Record<ShortcutCategory, typeof shortcuts> = {
      navigation: [],
      actions: [],
      modals: [],
    };

    shortcuts.forEach((shortcut) => {
      grouped[shortcut.category].push(shortcut);
    });

    return grouped;
  }, [shortcuts]);

  return (
    <Dialog
      open={isModalOpen('keyboardShortcuts')}
      onOpenChange={(open) => !open && closeModal('keyboardShortcuts')}
    >
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Keyboard shortcuts</DialogTitle>
          {/* sr-only, not removed: Radix warns when a Dialog has no Description. */}
          <DialogDescription className="sr-only">
            Keyboard shortcuts, grouped by category.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          {CATEGORY_ORDER.filter((category) => shortcutsByCategory[category].length > 0).map(
            (category, index) => (
              <Fragment key={category}>
                {index > 0 && <Separator />}
                <div>
                  <h3 className="mb-2 text-sm font-medium text-muted-foreground">
                    {CATEGORY_LABELS[category]}
                  </h3>
                  <div className="space-y-2">
                    {shortcutsByCategory[category].map((shortcut) => (
                      <div key={shortcut.id} className="flex items-center justify-between">
                        <span className="text-sm">{shortcut.description}</span>
                        {/* eslint-disable-next-line shadcn/no-arbitrary-values -- off the design pack's scale, kept as rendered (#160) */}
                        <kbd className="pointer-events-none inline-flex h-5 select-none items-center gap-1 rounded border bg-muted px-1.5 font-mono text-[10px] font-medium text-muted-foreground">
                          {formatShortcutKey(shortcut.key, isMac)}
                        </kbd>
                      </div>
                    ))}
                  </div>
                </div>
              </Fragment>
            )
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
