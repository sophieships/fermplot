import { beforeEach, vi } from 'vitest';
import type { KeyboardShortcutsContextValue, ModalId } from '@/lib/keyboard-shortcuts';

export const shortcutMocks = {
  isModalOpen: vi.fn<(modalId: ModalId) => boolean>(() => false),
  openModal: vi.fn(),
  closeModal: vi.fn(),
  toggleModal: vi.fn(),
};

const context: KeyboardShortcutsContextValue = { shortcuts: [], isMac: false, ...shortcutMocks };

export const useKeyboardShortcuts = () => context;

beforeEach(() => {
  shortcutMocks.isModalOpen.mockReset().mockReturnValue(false);
  shortcutMocks.openModal.mockReset();
  shortcutMocks.closeModal.mockReset();
  shortcutMocks.toggleModal.mockReset();
});
