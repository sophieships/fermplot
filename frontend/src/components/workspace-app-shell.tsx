import { lazy, Suspense } from 'react';
import { AppSidebar } from '@/components/app-sidebar';
import { BreadcrumbTitleProvider } from '@/components/breadcrumb-title-provider';
import { DemoBanner } from '@/components/demo-banner';
import {
  KeyboardShortcutsProvider,
  useKeyboardShortcuts,
} from '@/components/keyboard-shortcuts-provider';
import { SiteHeader } from '@/components/site-header';
import { StaleCatalogueBanner } from '@/components/stale-catalogue-banner';
import { Button } from '@/components/ui/button';
import { SidebarInset, SidebarProvider } from '@/components/ui/sidebar';
import { oidcMode } from '@/lib/auth-mode';
import { useCurrentUser } from '@/providers/auth-provider';

const SearchModal = lazy(() =>
  import('@/components/modals/search-modal').then((module) => ({ default: module.SearchModal }))
);

const WorkspaceModals = lazy(() => import('@/components/modals/workspace-modals'));

function ModalRegistry() {
  const { loadSearch, loadModals } = useKeyboardShortcuts();
  return (
    <>
      {loadSearch && (
        <Suspense fallback={null}>
          <SearchModal />
        </Suspense>
      )}
      {loadModals && (
        <Suspense fallback={null}>
          <WorkspaceModals />
        </Suspense>
      )}
    </>
  );
}

function WorkspaceStatus({
  title,
  description,
  onRetry,
}: {
  title: string;
  description?: string;
  onRetry?: () => void;
}): React.ReactElement {
  return (
    <div className="flex min-h-[50vh] items-center justify-center px-6">
      <div className="max-w-md text-center">
        <p className="text-base font-medium">{title}</p>
        {description ? <p className="text-muted-foreground mt-2 text-sm">{description}</p> : null}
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
  const {
    error,
    isAuthenticated,
    isLoading,
    isSwitching,
    isWorkspaceReady,
    principal,
    retry,
    scopeKey,
  } = useCurrentUser();

  let content: React.ReactNode = children;
  if (isLoading || isSwitching) {
    content = (
      <WorkspaceStatus title={isSwitching ? 'Switching workspace…' : 'Loading your workspace…'} />
    );
  } else if (error) {
    content = <WorkspaceStatus title="Identity unavailable" onRetry={retry} />;
  } else if (!isAuthenticated) {
    content = <WorkspaceStatus title="Not signed in" />;
  } else if (oidcMode() && principal?.workspaces.length === 0) {
    content = (
      <WorkspaceStatus
        title="No workspace yet"
        description="Ask your administrator to add you to a workspace, then refresh this page."
      />
    );
  } else if (!isWorkspaceReady) {
    content = (
      <WorkspaceStatus
        title="Choose a workspace"
        description="Select one from your profile menu."
      />
    );
  }

  return (
    // `h-svh` only while a `fill` page is mounted: a `min-h-0 flex-1` chain bounds nothing
    // without a definite height, and unbounded it put the runs table on the window scrollbar.
    <SidebarProvider className="has-data-[fill=true]:h-svh">
      <KeyboardShortcutsProvider>
        <BreadcrumbTitleProvider>
          <AppSidebar variant="inset" />
          {/* min-w-0: a flex item's automatic minimum is its widest child, so without it a wide
              table scrolls the page sideways under the fixed sidebar. */}
          <SidebarInset className="min-w-0">
            <SiteHeader />
            <DemoBanner />
            <StaleCatalogueBanner />
            {/* min-h-0: lets a page that scrolls its own body (the runs table) size against this
                box instead of overflowing it. */}
            <div key={scopeKey} className="flex min-h-0 flex-1 flex-col">
              {content}
            </div>
          </SidebarInset>
        </BreadcrumbTitleProvider>
        <ModalRegistry />
      </KeyboardShortcutsProvider>
    </SidebarProvider>
  );
}
