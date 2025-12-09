"use client";

import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { useKeyboardShortcuts } from "@/components/keyboard-shortcuts-provider";

export function SearchModal() {
  const { isModalOpen, closeModal } = useKeyboardShortcuts();

  return (
    <Dialog
      open={isModalOpen("search")}
      onOpenChange={(open) => !open && closeModal("search")}
    >
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Search</DialogTitle>
        </DialogHeader>
        <div className="space-y-4">
          <Input
            type="search"
            placeholder="Search runs, projects, data..."
            autoFocus
          />
          <p className="text-sm text-muted-foreground">
            Start typing to search...
          </p>
        </div>
      </DialogContent>
    </Dialog>
  );
}
