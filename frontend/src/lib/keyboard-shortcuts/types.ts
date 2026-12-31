import type { LinkProps } from '@tanstack/react-router';

export type ShortcutCategory = 'navigation' | 'actions' | 'modals';

export type ModalId = 'search' | 'keyboardShortcuts' | 'help' | 'settings';

type ShortcutAction =
  | { type: 'navigate'; path: NonNullable<LinkProps['to']> }
  | { type: 'toggleSidebar' }
  | { type: 'openModal'; modalId: ModalId };

export interface KeyboardShortcut {
  id: string;
  key: string;
  description: string;
  category: ShortcutCategory;
  action: ShortcutAction;
}

/**
 * At most one modal is open at a time: they are all Radix dialogs, and two overlapping layers
 * leave the one that closes second unable to restore `pointer-events` on the body.
 */
export interface KeyboardShortcutsContextValue {
  shortcuts: KeyboardShortcut[];
  isModalOpen: (modalId: ModalId) => boolean;
  loadSearch: boolean;
  loadModals: boolean;
  preloadModal: (modalId: ModalId) => void;
  openModal: (modalId: ModalId) => void;
  closeModal: (modalId: ModalId) => void;
  toggleModal: (modalId: ModalId) => void;
  isMac: boolean;
}
