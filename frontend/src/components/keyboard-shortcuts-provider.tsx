import { useNavigate } from '@tanstack/react-router';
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
  const navigate = useNavigate();
  const { toggleSidebar } = useSidebar();
  const [isMac, setIsMac] = React.useState(false);
  // One id, not a set: two Radix dialogs open at once left `pointer-events: none` on the
  // body after the second closed.
  const [openModalId, setOpenModalId] = React.useState<ModalId | null>(null);

  React.useEffect(() => {
    setIsMac(getIsMac());
  }, []);

  const isModalOpen = React.useCallback(
    (modalId: ModalId) => openModalId === modalId,
    [openModalId]
  );

  const [loadSearch, setLoadSearch] = React.useState(false);
  const [loadModals, setLoadModals] = React.useState(false);
  const preloadModal = React.useCallback((modalId: ModalId) => {
    if (modalId === 'search') setLoadSearch(true);
    else setLoadModals(true);
  }, []);

  const openModal = React.useCallback(
    (modalId: ModalId) => {
      preloadModal(modalId);
      setOpenModalId(modalId);
    },
    [preloadModal]
  );

  // Scoped: a dialog's onOpenChange fires while another dialog replaces it.
  const closeModal = React.useCallback((modalId: ModalId) => {
    setOpenModalId((current) => (current === modalId ? null : current));
  }, []);

  const toggleModal = React.useCallback(
    (modalId: ModalId) => {
      preloadModal(modalId);
      setOpenModalId((current) => (current === modalId ? null : modalId));
    },
    [preloadModal]
  );

  React.useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (isInputElement(event.target)) return;

      if (!(event.metaKey || event.ctrlKey)) return;

      const shortcut = KEYBOARD_SHORTCUTS.find((s) => {
        if (s.key === '/') {
          return event.key === '/' || event.key === '?';
        }
        return event.key.toLowerCase() === s.key.toLowerCase();
      });

      if (!shortcut) return;

      event.preventDefault();

      switch (shortcut.action.type) {
        case 'navigate':
          void navigate({ to: shortcut.action.path });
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
  }, [navigate, toggleSidebar, toggleModal]);

  const contextValue = React.useMemo<KeyboardShortcutsContextValue>(
    () => ({
      shortcuts: KEYBOARD_SHORTCUTS,
      isModalOpen,
      loadSearch,
      loadModals,
      preloadModal,
      openModal,
      closeModal,
      toggleModal,
      isMac,
    }),
    [isModalOpen, loadSearch, loadModals, preloadModal, openModal, closeModal, toggleModal, isMac]
  );

  return (
    <KeyboardShortcutsContext.Provider value={contextValue}>
      {children}
    </KeyboardShortcutsContext.Provider>
  );
}

export function useKeyboardShortcuts(): KeyboardShortcutsContextValue {
  const context = React.useContext(KeyboardShortcutsContext);
  if (!context) {
    throw new Error('useKeyboardShortcuts must be used within a KeyboardShortcutsProvider');
  }
  return context;
}
