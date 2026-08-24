'use client';

import { useRouter } from 'next/navigation';
import * as React from 'react';

import { useSidebar } from '@/components/ui/sidebar';
import type { KeyboardShortcutsContextValue, ModalId } from '@/lib/keyboard-shortcuts';
import { getIsMac, isInputElement, KEYBOARD_SHORTCUTS } from '@/lib/keyboard-shortcuts';

const KeyboardShortcutsContext = React.createContext<KeyboardShortcutsContextValue | null>(null);

interface KeyboardShortcutsProviderProps {
  children: React.ReactNode;
}

export function KeyboardShortcutsProvider({
  children,
}: KeyboardShortcutsProviderProps): React.ReactElement {
  const router = useRouter();
  const { toggleSidebar } = useSidebar();
  const [isMac, setIsMac] = React.useState(false);
  // One id, not a set of them. Every modal in this registry is a Radix dialog, and two
  // of them open at once left the app with `pointer-events: none` still on the body
  // after the second closed -- the click that reopened a dialog then did nothing and
  // the user had to click twice. A single slot makes that state unreachable, and
  // "opening B closes A" is the behaviour these modals wanted anyway.
  const [openModalId, setOpenModalId] = React.useState<ModalId | null>(null);

  // Detect platform on mount (SSR-safe)
  React.useEffect(() => {
    setIsMac(getIsMac());
  }, []);

  // Modal state management
  const isModalOpen = React.useCallback(
    (modalId: ModalId) => openModalId === modalId,
    [openModalId]
  );

  const openModal = React.useCallback((modalId: ModalId) => {
    setOpenModalId(modalId);
  }, []);

  // Scoped to the caller's own id: a dialog's onOpenChange fires while it is being
  // replaced by another, and an unscoped close would shut the incoming one instead.
  const closeModal = React.useCallback((modalId: ModalId) => {
    setOpenModalId((current) => (current === modalId ? null : current));
  }, []);

  const toggleModal = React.useCallback((modalId: ModalId) => {
    setOpenModalId((current) => (current === modalId ? null : modalId));
  }, []);

  // Global keyboard shortcut handler
  React.useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      // Skip if user is typing in an input field
      if (isInputElement(event.target)) return;

      // Must have Cmd (Mac) or Ctrl (Windows/Linux)
      if (!(event.metaKey || event.ctrlKey)) return;

      // Find matching shortcut
      const shortcut = KEYBOARD_SHORTCUTS.find((s) => {
        // Handle "/" which requires shift to type "?"
        if (s.key === '/') {
          return event.key === '/' || event.key === '?';
        }
        return event.key.toLowerCase() === s.key.toLowerCase();
      });

      if (!shortcut) return;

      // Prevent default browser behavior (e.g., Cmd+D for bookmark)
      event.preventDefault();

      // Execute the shortcut action
      switch (shortcut.action.type) {
        case 'navigate':
          router.push(shortcut.action.path);
          break;
        case 'toggleSidebar':
          toggleSidebar();
          break;
        case 'openModal':
          toggleModal(shortcut.action.modalId);
          break;
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [router, toggleSidebar, toggleModal]);

  const contextValue = React.useMemo<KeyboardShortcutsContextValue>(
    () => ({
      shortcuts: KEYBOARD_SHORTCUTS,
      isModalOpen,
      openModal,
      closeModal,
      toggleModal,
      isMac,
    }),
    [isModalOpen, openModal, closeModal, toggleModal, isMac]
  );

  return (
    <KeyboardShortcutsContext.Provider value={contextValue}>
      {children}
    </KeyboardShortcutsContext.Provider>
  );
}

/** Access keyboard shortcuts context (requires KeyboardShortcutsProvider). */
export function useKeyboardShortcuts(): KeyboardShortcutsContextValue {
  const context = React.useContext(KeyboardShortcutsContext);
  if (!context) {
    throw new Error('useKeyboardShortcuts must be used within a KeyboardShortcutsProvider');
  }
  return context;
}
