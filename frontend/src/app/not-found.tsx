'use client';

import { IconArrowLeft, IconHome } from '@tabler/icons-react';
import Link from 'next/link';

import { Button } from '@/components/ui/button';
import { WorkspaceAppShell } from '@/components/workspace-app-shell';

// The root not-found must live at the app root to catch unmatched URLs, which
// puts it outside the (dashboard) group; wrapping it in the shell here keeps
// the sidebar around the 404, as it was when the root layout owned the shell.
export default function NotFound() {
  return (
    <WorkspaceAppShell>
      <NotFoundContent />
    </WorkspaceAppShell>
  );
}

function NotFoundContent() {
  return (
    <div className="flex min-h-[60vh] flex-col items-center justify-center space-y-6 text-center">
      <div className="space-y-2">
        <h1 className="text-6xl font-bold text-muted-foreground">404</h1>
        <h2 className="text-2xl font-semibold">Page Not Found</h2>
        <p className="text-muted-foreground max-w-md">
          Sorry, we couldn&apos;t find the page you&apos;re looking for. It might have been moved,
          deleted, or you entered the wrong URL.
        </p>
      </div>

      <div className="flex gap-4">
        <Button asChild>
          <Link href="/">
            <IconHome className="h-4 w-4" />
            Go Home
          </Link>
        </Button>

        <Button variant="outline" onClick={() => window.history.back()}>
          <IconArrowLeft className="h-4 w-4" />
          Go Back
        </Button>
      </div>
    </div>
  );
}
