import { screen } from '@testing-library/react';
import { type ReactElement, type ReactNode, useEffect } from 'react';
import {
  KeyboardShortcutsProvider,
  useKeyboardShortcuts,
} from '@/components/keyboard-shortcuts-provider';
import { ThemeProvider } from '@/components/theme-provider';
import { SidebarProvider } from '@/components/ui/sidebar';
import type { ModalId } from '@/lib/keyboard-shortcuts';
import { type RenderAppOptions, renderApp } from './test-app';

const MODALS: ModalId[] = ['search', 'keyboardShortcuts', 'help', 'settings'];

function ModalRegistry({ open }: { open?: ModalId }) {
  const { isModalOpen, openModal } = useKeyboardShortcuts();
  useEffect(() => {
    if (open) openModal(open);
  }, [open, openModal]);
  return <p data-testid="open-modal">{MODALS.find(isModalOpen) ?? 'none'}</p>;
}

interface RenderInChromeOptions extends Omit<RenderAppOptions, 'wrapper'> {
  /** The modal the registry opens once the page has mounted. */
  open?: ModalId;
}

/** `renderApp` inside the real theme, sidebar and shortcut providers of the workspace shell. */
export function renderInChrome(ui: ReactElement, { open, ...options }: RenderInChromeOptions = {}) {
  function Chrome({ children }: { children: ReactNode }) {
    return (
      <ThemeProvider>
        <SidebarProvider>
          <KeyboardShortcutsProvider>
            {children}
            <ModalRegistry open={open} />
          </KeyboardShortcutsProvider>
        </SidebarProvider>
      </ThemeProvider>
    );
  }
  return renderApp(ui, { ...options, wrapper: Chrome });
}

export const openModalId = () => screen.getByTestId('open-modal').textContent;
