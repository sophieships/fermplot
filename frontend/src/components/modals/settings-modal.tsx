'use client';

import Link from 'next/link';
import { useKeyboardShortcuts } from '@/components/keyboard-shortcuts-provider';
import { ThemeToggle } from '@/components/theme-toggle';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { canManageAgentCredentials } from '@/features/settings/lib/credential-management';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { useCurrentUser } from '@/providers/auth-provider';

/**
 * Settings dialog, owned by the modal registry: a Dialog inside the sidebar tree opened
 * as a second modal layer (see KeyboardShortcutsProvider).
 */
export function SettingsModal(): React.ReactElement {
  const { isModalOpen, closeModal } = useKeyboardShortcuts();
  const { principal } = useCurrentUser();
  const capabilities = useSessionCapabilities();
  const credentials =
    capabilities.enabled('agent_access') &&
    canManageAgentCredentials(principal?.active_workspace?.role);

  return (
    <Dialog open={isModalOpen('settings')} onOpenChange={(open) => !open && closeModal('settings')}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Settings</DialogTitle>
          {/* sr-only, not removed: Radix warns when a Dialog has no Description. */}
          <DialogDescription className="sr-only">Preferences for this browser.</DialogDescription>
        </DialogHeader>
        <ThemeToggle />
        {credentials ? (
          <Button variant="outline" asChild onClick={() => closeModal('settings')}>
            <Link href="/settings/agent-credentials">Agent credentials</Link>
          </Button>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
