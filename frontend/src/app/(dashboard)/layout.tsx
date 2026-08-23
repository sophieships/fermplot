import { WorkspaceAppShell } from '@/components/workspace-app-shell';

/**
 * Every workspace-scoped route renders inside the sidebar shell. The shell lives
 * here rather than in the root layout so that the `(auth)` routes — sign-in,
 * access requests, invite acceptance — render without a sidebar and without any
 * component that needs a workspace context.
 */
export default function DashboardLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return <WorkspaceAppShell>{children}</WorkspaceAppShell>;
}
