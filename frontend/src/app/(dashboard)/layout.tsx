import { SessionBoundary } from '@/components/session-boundary';
import { WorkspaceAppShell } from '@/components/workspace-app-shell';

// The shell lives here, not in the root layout, so the `(auth)` routes render without any
// component that needs a workspace context.
export default function DashboardLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <SessionBoundary>
      <WorkspaceAppShell>{children}</WorkspaceAppShell>
    </SessionBoundary>
  );
}
