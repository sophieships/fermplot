'use client';

import { IconClock, IconSearch } from '@tabler/icons-react';
import { useKeyboardShortcuts } from '@/components/keyboard-shortcuts-provider';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';

export function SearchModal() {
  const { isModalOpen, closeModal } = useKeyboardShortcuts();

  return (
    <Dialog open={isModalOpen('search')} onOpenChange={(open) => !open && closeModal('search')}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Search</DialogTitle>
        </DialogHeader>
        <div className="flex flex-col items-center justify-center gap-4 py-8 text-center">
          <div className="rounded-full bg-muted p-4">
            <IconSearch className="h-8 w-8 text-muted-foreground" />
          </div>
          <div className="space-y-1">
            <p className="text-muted-foreground">
              Global search across runs, projects, and data is coming soon.
            </p>
          </div>
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <IconClock className="h-4 w-4" />
            <span>Coming Soon</span>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
