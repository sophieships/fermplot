import { HelpModal } from '@/components/modals/help-modal';
import { KeyboardShortcutsModal } from '@/components/modals/keyboard-shortcuts-modal';
import { SettingsModal } from '@/components/modals/settings-modal';

export default function WorkspaceModals() {
  return (
    <>
      <KeyboardShortcutsModal />
      <HelpModal />
      <SettingsModal />
    </>
  );
}
