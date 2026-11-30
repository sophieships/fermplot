'use client';

import { IconArrowLeft, IconHome } from '@tabler/icons-react';
import { Button } from '@/components/ui/button';
import { WorkspaceAppShell } from '@/components/workspace-app-shell';
import { Link } from '@/lib/navigation';

// The root not-found must live at the app root, outside the (dashboard) group, so the
// shell is wrapped here.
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
        <h2 className="text-2xl font-semibold">Page not found</h2>
      </div>

      <div className="flex gap-4">
        <Button asChild>
          <Link href="/">
            <IconHome className="h-4 w-4" />
            Go home
          </Link>
        </Button>

        <Button variant="outline" onClick={() => window.history.back()}>
          <IconArrowLeft className="h-4 w-4" />
          Go back
        </Button>
      </div>
    </div>
  );
}
