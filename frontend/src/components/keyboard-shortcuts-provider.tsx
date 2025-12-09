"use client";

import * as React from "react";
import { useRouter } from "next/navigation";

import { useSidebar } from "@/components/ui/sidebar";
import {
  getIsMac,
  isInputElement,
  KEYBOARD_SHORTCUTS,
} from "@/lib/keyboard-shortcuts";
import type {
  KeyboardShortcutsContextValue,
  ModalId,
} from "@/lib/keyboard-shortcuts";

const KeyboardShortcutsContext =
  React.createContext<KeyboardShortcutsContextValue | null>(null);

interface KeyboardShortcutsProviderProps {
  children: React.ReactNode;
}

export function KeyboardShortcutsProvider({
  children,
}: KeyboardShortcutsProviderProps) {
  const router = useRouter();
  const { toggleSidebar } = useSidebar();
  const [isMac, setIsMac] = React.useState(false);
  const [openModals, setOpenModals] = React.useState<Set<ModalId>>(new Set());

  // Detect platform on mount (SSR-safe)
  React.useEffect(() => {
    setIsMac(getIsMac());
  }, []);

  // Modal state management
  const isModalOpen = React.useCallback(
    (modalId: ModalId) => openModals.has(modalId),
    [openModals]
  );

  const openModal = React.useCallback((modalId: ModalId) => {
    setOpenModals((prev) => new Set(prev).add(modalId));
  }, []);

  const closeModal = React.useCallback((modalId: ModalId) => {
    setOpenModals((prev) => {
      const next = new Set(prev);
      next.delete(modalId);
      return next;
    });
  }, []);

  const toggleModal = React.useCallback((modalId: ModalId) => {
    setOpenModals((prev) => {
      const next = new Set(prev);
      if (next.has(modalId)) {
        next.delete(modalId);
      } else {
        next.add(modalId);
      }
      return next;
    });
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
        if (s.key === "/") {
          return event.key === "/" || event.key === "?";
        }
        return event.key.toLowerCase() === s.key.toLowerCase();
      });

      if (!shortcut) return;

      // Prevent default browser behavior (e.g., Cmd+D for bookmark)
      event.preventDefault();

      // Execute the shortcut action
      switch (shortcut.action.type) {
        case "navigate":
          router.push(shortcut.action.path);
          break;
        case "toggleSidebar":
          toggleSidebar();
          break;
        case "openModal":
          toggleModal(shortcut.action.modalId);
          break;
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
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

/**
 * Hook to access keyboard shortcuts context.
 *
 * Must be used within a KeyboardShortcutsProvider.
 */
export function useKeyboardShortcuts(): KeyboardShortcutsContextValue {
  const context = React.useContext(KeyboardShortcutsContext);
  if (!context) {
    throw new Error(
      "useKeyboardShortcuts must be used within a KeyboardShortcutsProvider"
    );
  }
  return context;
}
