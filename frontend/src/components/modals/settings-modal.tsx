import { IconDeviceDesktop, IconDownload, IconMoon, IconSun } from '@tabler/icons-react';
import { Link } from '@tanstack/react-router';
import { useEffect, useRef, useState } from 'react';
import { useKeyboardShortcuts } from '@/components/keyboard-shortcuts-provider';
import { useTheme } from '@/components/theme-provider';
import { THEME_CYCLE } from '@/components/theme-toggle';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Label } from '@/components/ui/label';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { workspaceExportAPI } from '@/lib/api/endpoints/workspace-export';
import { isAPIError, isNetworkError, isTimeoutError } from '@/lib/api/errors';
import { canManageAgentCredentials } from '@/lib/credential-management';
import { downloadFile } from '@/lib/download';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import { toast } from '@/lib/toast';
import { isWorkspaceAdmin } from '@/lib/workspace-admin';
import { useCurrentUser } from '@/providers/auth-provider';

function workspaceExportErrorMessage(error: unknown): string {
  if (isAPIError(error)) {
    if (error.status === 403) return 'Only a workspace admin can export a workspace archive.';
    return getApiErrorMessage(error);
  }
  if (isTimeoutError(error)) {
    return 'The workspace export timed out. Export individual runs or use pg_dump.';
  }
  if (isNetworkError(error)) {
    return 'Could not reach the server. Check your connection and try again.';
  }
  return getApiErrorMessage(error);
}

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
  const isAdmin = isWorkspaceAdmin(principal?.active_workspace?.role);

  const [exporting, setExporting] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  function handleOpenChange(open: boolean) {
    if (!open) {
      abortRef.current?.abort();
      closeModal('settings');
    }
  }

  function handleExportWorkspace() {
    if (exporting) return;
    const controller = new AbortController();
    abortRef.current = controller;
    setExporting(true);
    workspaceExportAPI
      .download({ signal: controller.signal })
      .then(({ blob, filename }) => {
        if (controller.signal.aborted) return;
        if (blob.size === 0) {
          throw new Error('The workspace export came back empty. Try again shortly.');
        }
        downloadFile(blob, filename ?? 'workspace-export.zip');
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        logError(error, { operation: 'exportWorkspaceBundle' });
        toast.error(workspaceExportErrorMessage(error));
      })
      .finally(() => {
        if (abortRef.current === controller) abortRef.current = null;
        setExporting(false);
      });
  }

  return (
    <Dialog open={isModalOpen('settings')} onOpenChange={handleOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Settings</DialogTitle>
          {/* sr-only, not removed: Radix warns when a Dialog has no Description. */}
          <DialogDescription className="sr-only">Preferences for this browser.</DialogDescription>
        </DialogHeader>
        <ThemeToggle />
        {credentials ? (
          <Button variant="outline" asChild onClick={() => closeModal('settings')}>
            <Link to="/settings/agent-credentials">Agent credentials</Link>
          </Button>
        ) : null}
        {isAdmin ? (
          <>
            <Button variant="outline" asChild onClick={() => closeModal('settings')}>
              <Link to="/settings/audit-log">Audit log</Link>
            </Button>
            <Button
              type="button"
              variant="outline"
              disabled={exporting}
              onClick={handleExportWorkspace}
            >
              <IconDownload className="h-4 w-4" aria-hidden="true" />
              {exporting ? 'Exporting…' : 'Export workspace ZIP'}
            </Button>
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function ThemeToggle(): React.ReactElement {
  const { theme, setTheme } = useTheme();

  return (
    <div className="space-y-3">
      <Label>Theme</Label>
      <ToggleGroup
        type="single"
        value={theme}
        onValueChange={(value) => {
          const choice = THEME_CYCLE.find((option) => option === value);
          if (choice) setTheme(choice);
        }}
        className="grid w-full grid-cols-3"
      >
        <ToggleGroupItem value="light" aria-label="Light theme" layout="stacked">
          <IconSun className="h-4 w-4" />
          <span className="text-xs">Light</span>
        </ToggleGroupItem>
        <ToggleGroupItem value="dark" aria-label="Dark theme" layout="stacked">
          <IconMoon className="h-4 w-4" />
          <span className="text-xs">Dark</span>
        </ToggleGroupItem>
        <ToggleGroupItem value="system" aria-label="System theme" layout="stacked">
          <IconDeviceDesktop className="h-4 w-4" />
          <span className="text-xs">System</span>
        </ToggleGroupItem>
      </ToggleGroup>
    </div>
  );
}
