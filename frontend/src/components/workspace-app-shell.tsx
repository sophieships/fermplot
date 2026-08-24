'use client';

import { AppSidebar } from '@/components/app-sidebar';
import { BreadcrumbTitleProvider } from '@/components/breadcrumb-title-provider';
import { FeatureErrorBoundary } from '@/components/feature-error-boundary';
import { KeyboardShortcutsProvider } from '@/components/keyboard-shortcuts-provider';
import { HelpModal } from '@/components/modals/help-modal';
import { KeyboardShortcutsModal } from '@/components/modals/keyboard-shortcuts-modal';
import { SearchModal } from '@/components/modals/search-modal';
import { SettingsModal } from '@/components/modals/settings-modal';
import { SiteHeader } from '@/components/site-header';
import { Button } from '@/components/ui/button';
import { SidebarInset, SidebarProvider } from '@/components/ui/sidebar';
import { useCurrentUser } from '@/providers/auth-provider';

function WorkspaceStatus({
  title,
  description,
  onRetry,
}: {
  title: string;
  description: string;
  onRetry?: () => void;
}): React.ReactElement {
  return (
    <div className="flex min-h-[50vh] items-center justify-center px-6">
      <div className="max-w-md text-center">
        <p className="text-base font-medium">{title}</p>
        <p className="text-muted-foreground mt-2 text-sm">{description}</p>
        {onRetry && (
          <Button className="mt-4" variant="outline" onClick={onRetry}>
            Retry
          </Button>
        )}
      </div>
    </div>
  );
}

export function WorkspaceAppShell({ children }: { children: React.ReactNode }): React.ReactElement {
  const { error, isAuthenticated, isLoading, isSwitching, isWorkspaceReady, retry, scopeKey } =
    useCurrentUser();

  let content: React.ReactNode = children;
  if (isLoading || isSwitching) {
    content = (
      <WorkspaceStatus
        title={isSwitching ? 'Switching workspace…' : 'Loading your workspace…'}
        description="Preparing an isolated view of your fermPlot data."
      />
    );
  } else if (error) {
    content = (
      <WorkspaceStatus
        title="Identity unavailable"
        description="fermPlot could not verify your current profile. Check your connection and try again."
        onRetry={retry}
      />
    );
  } else if (!isAuthenticated) {
    content = (
      <WorkspaceStatus
        title="Not signed in"
        description="An authenticated profile is required to view workspace data."
      />
    );
  } else if (!isWorkspaceReady) {
    content = (
      <WorkspaceStatus
        title="Choose a workspace"
        description="Select one from your profile menu before opening workspace data."
      />
    );
  }

  return (
    <SidebarProvider>
      <KeyboardShortcutsProvider>
        <BreadcrumbTitleProvider>
          <AppSidebar variant="inset" />
          <SidebarInset>
            <SiteHeader />
            {/* min-h-0 so a page that wants to own the viewport -- the runs table, which
                scrolls its own body and pins its pagination -- can size against this box
                instead of overflowing it. */}
            <FeatureErrorBoundary key={scopeKey} featureName="Application">
              <div className="flex min-h-0 flex-1 flex-col">{content}</div>
            </FeatureErrorBoundary>
          </SidebarInset>
        </BreadcrumbTitleProvider>
        <KeyboardShortcutsModal />
        <SearchModal />
        <HelpModal />
        <SettingsModal />
      </KeyboardShortcutsProvider>
    </SidebarProvider>
  );
}
