/**
 * Type definitions for the keyboard shortcuts system.
 */

/** Categories for organizing shortcuts in the help modal. */
export type ShortcutCategory = 'navigation' | 'actions' | 'modals';

/** Identifiers for modals that can be controlled via keyboard. */
export type ModalId = 'search' | 'keyboardShortcuts' | 'help' | 'settings';

/** Action types that a shortcut can trigger. */
export type ShortcutAction =
  | { type: 'navigate'; path: string }
  | { type: 'toggleSidebar' }
  | { type: 'openModal'; modalId: ModalId };

/** Definition of a single keyboard shortcut. */
export interface KeyboardShortcut {
  /** Unique identifier for the shortcut. */
  id: string;
  /** The key to press (e.g., "d", "k", "/"). */
  key: string;
  /** Human-readable description shown in help modal. */
  description: string;
  /** Category for grouping in help modal. */
  category: ShortcutCategory;
  /** Action to execute when triggered. */
  action: ShortcutAction;
}

/**
 * Context value provided by KeyboardShortcutsProvider.
 *
 * At most one modal is open at a time: they are all Radix dialogs, and two overlapping
 * modal layers leave the one that closes second unable to restore `pointer-events` on
 * the body, which is what made the first click after a dialog closed do nothing.
 */
export interface KeyboardShortcutsContextValue {
  /** All registered shortcuts. */
  shortcuts: KeyboardShortcut[];
  /** Check if a modal is currently open. */
  isModalOpen: (modalId: ModalId) => boolean;
  /** Open a modal, closing whichever one was open. */
  openModal: (modalId: ModalId) => void;
  /** Close a specific modal. */
  closeModal: (modalId: ModalId) => void;
  /** Toggle a modal's open state. */
  toggleModal: (modalId: ModalId) => void;
  /** Whether the user is on macOS (affects displayed modifier key). */
  isMac: boolean;
}
