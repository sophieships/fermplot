'use client';

import { IconKeyboard } from '@tabler/icons-react';
import { useKeyboardShortcuts } from '@/components/keyboard-shortcuts-provider';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Separator } from '@/components/ui/separator';
import { ONBOARDING_STEPS } from '@/lib/onboarding';

export function HelpModal() {
  const { isModalOpen, closeModal, openModal } = useKeyboardShortcuts();

  return (
    <Dialog open={isModalOpen('help')} onOpenChange={(open) => !open && closeModal('help')}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Get help</DialogTitle>
          {/* sr-only, not removed: Radix warns when a Dialog has no Description. */}
          <DialogDescription className="sr-only">
            Getting started, shortcuts, and references.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          <div>
            <h3 className="mb-2 text-sm font-medium text-muted-foreground">Getting started</h3>
            <ol className="space-y-2">
              {ONBOARDING_STEPS.map((step, index) => (
                <li key={step} className="flex items-start gap-3">
                  <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-medium text-muted-foreground">
                    {index + 1}
                  </span>
                  <span className="text-sm">{step}</span>
                </li>
              ))}
            </ol>
          </div>
          <Separator />
          <div>
            <h3 className="mb-2 text-sm font-medium text-muted-foreground">Keyboard shortcuts</h3>
            <Button variant="outline" size="sm" onClick={() => openModal('keyboardShortcuts')}>
              <IconKeyboard className="h-4 w-4" />
              Show keyboard shortcuts
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
