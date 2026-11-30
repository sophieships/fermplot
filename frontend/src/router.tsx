import {
  type AnyRoute,
  createRootRoute,
  createRoute,
  createRouter,
  type ErrorComponentProps,
  type ErrorRouteComponent,
  notFound,
  Outlet,
  type ParsedLocation,
  type RouteComponent,
  type RouterHistory,
  redirect,
  useRouterState,
} from '@tanstack/react-router';
import { type ComponentType, lazy, useEffect } from 'react';
import { CapabilityGate } from '@/components/capability-gate';
import {
  ErrorFallbackCard,
  FeatureErrorBoundary,
  FeatureErrorFallback,
} from '@/components/feature-error-boundary';
import { NotFound } from '@/components/not-found';
import { QueryProvider } from '@/components/query-provider';
import { SessionBoundary } from '@/components/session-boundary';
import { ThemeProvider } from '@/components/theme-provider';
import { Toaster } from '@/components/ui/sonner';
import { WorkspaceAppShell } from '@/components/workspace-app-shell';
import { AuthLayout } from '@/features/auth/components/auth-layout';
import { asError } from '@/lib/error-utils';
import { useParams, useSearchParams } from '@/lib/navigation';
import type { CapabilityName } from '@/lib/validation/capabilities.schema';
import { AuthProvider } from '@/providers/auth-provider';

declare module '@tanstack/react-router' {
  interface StaticDataRouteOption {
    title?: string;
  }
}

const LoginForm = lazy(() =>
  import('@/features/auth/components/login-form').then((m) => ({ default: m.LoginForm }))
);
const DemoEntry = lazy(() =>
  import('@/features/auth/components/demo-entry').then((m) => ({ default: m.DemoEntry }))
);
const ForgotPasswordForm = lazy(() =>
  import('@/features/auth/components/forgot-password-form').then((m) => ({
    default: m.ForgotPasswordForm,
  }))
);
const AcceptInviteForm = lazy(() =>
  import('@/features/auth/components/accept-invite-form').then((m) => ({
    default: m.AcceptInviteForm,
  }))
);
const RequestAccessForm = lazy(() =>
  import('@/features/auth/components/request-access-form').then((m) => ({
    default: m.RequestAccessForm,
  }))
);
const ResetPasswordForm = lazy(() =>
  import('@/features/auth/components/reset-password-form').then((m) => ({
    default: m.ResetPasswordForm,
  }))
);
const MetricsPage = lazy(() =>
  import('@/features/data-library/components/metrics-page').then((m) => ({
    default: m.MetricsPage,
  }))
);
const DashboardView = lazy(() => import('@/features/dashboard/dashboard-view'));
const AccessRequestsView = lazy(() => import('@/features/access-requests/access-requests-view'));
const AnalyticsView = lazy(() => import('@/features/analytics/analytics-view'));
const CompareView = lazy(() => import('@/features/comparison/compare-view'));
const ArtifactsView = lazy(() => import('@/features/artifacts/artifacts-view'));
const ArtifactDetailView = lazy(() => import('@/features/artifacts/artifact-detail-view'));
const BoardsView = lazy(() => import('@/features/boards/boards-view'));
const BoardEditorView = lazy(() => import('@/features/boards/board-editor-view'));
const TemplatesView = lazy(() => import('@/features/boards/templates-view'));
const DataLibraryView = lazy(() => import('@/features/data-library/data-library-view'));
const SourceProfilesView = lazy(() => import('@/features/source-profiles/source-profiles-view'));
const SourceProfileView = lazy(() => import('@/features/source-profiles/source-profile-view'));
const BatchView = lazy(() => import('@/features/upload-batch/batch-view'));
const ExperimentsView = lazy(() => import('@/features/experiments/experiments-view'));
const ExperimentDetailView = lazy(() => import('@/features/experiments/experiment-detail-view'));
const ReportsView = lazy(() => import('@/features/reports/reports-view'));
const ReportDetailView = lazy(() => import('@/features/reports/report-detail-view'));
const RunsView = lazy(() => import('@/features/runs/runs-view'));
const RunDetailView = lazy(() => import('@/features/runs/run-detail-view'));
const AgentCredentialsView = lazy(() => import('@/features/settings/agent-credentials-view'));
const UploadView = lazy(() => import('@/features/upload/upload-view'));

export function parseSearch(searchStr: string): Record<string, string | string[]> {
  const search: Record<string, string | string[]> = {};
  for (const [key, value] of new URLSearchParams(searchStr)) {
    search[key] = Object.hasOwn(search, key) ? [search[key], value].flat() : value;
  }
  return search;
}

export function stringifySearch(search: Record<string, unknown>): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(search)) {
    for (const item of [value].flat()) {
      if (item !== undefined) params.append(key, String(item));
    }
  }
  const text = params.toString();
  return text ? `?${text}` : '';
}

function DocumentTitle() {
  const title = useRouterState({
    select: (state) => state.matches.map((match) => match.staticData.title).findLast(Boolean),
  });
  useEffect(() => {
    document.title = title ?? 'fermPlot';
  }, [title]);
  return null;
}

function Root() {
  return (
    <ThemeProvider>
      <QueryProvider>
        <AuthProvider>
          <DocumentTitle />
          <Outlet />
          {/* Every toast() renders here. Keep it outside the dashboard shell so none of the
              shell's early-return states can unmount it. */}
          <Toaster />
        </AuthProvider>
      </QueryProvider>
    </ThemeProvider>
  );
}

function RootError({ error, reset }: ErrorComponentProps) {
  useEffect(() => {
    console.error('Global error:', error);
  }, [error]);
  return (
    <ErrorFallbackCard
      error={asError(error)}
      reset={reset}
      featureName="Application"
      minHeightClassName="min-h-screen"
      onLeave={() => window.location.assign('/')}
    />
  );
}

function AppError({ error, reset }: ErrorComponentProps) {
  useEffect(() => {
    console.error(error);
  }, [error]);
  return (
    <FeatureErrorFallback
      error={asError(error)}
      reset={reset}
      featureName="Application"
      minHeightClassName="min-h-screen"
    />
  );
}

function AnalyticsError({ error, reset }: ErrorComponentProps) {
  useEffect(() => {
    console.error('Analytics error:', error);
  }, [error]);
  return <FeatureErrorFallback error={asError(error)} reset={reset} featureName="Analytics" />;
}

function gated(capability: CapabilityName, View: ComponentType) {
  return function Gated() {
    return (
      <CapabilityGate capability={capability}>
        <View />
      </CapabilityGate>
    );
  };
}

function CompareRoute() {
  return (
    <FeatureErrorBoundary featureName="Compare">
      <CompareView />
    </FeatureErrorBoundary>
  );
}

function ArtifactDetailRoute() {
  return <ArtifactDetailView artifactId={useParams<{ id: string }>().id} />;
}

function BoardEditorRoute() {
  return <BoardEditorView boardId={useParams<{ id: string }>().id} />;
}

function SourceProfileRoute() {
  return <SourceProfileView profileId={useParams<{ id: string }>().id} />;
}

function BatchRoute() {
  const { id } = useParams<{ id: string }>();
  const search = useSearchParams();
  const batch = search.getAll('batch');
  return (
    <BatchView
      profileId={id}
      revisionId={search.getAll('revision')[0]}
      batchId={batch.length === 1 ? batch[0] : null}
    />
  );
}

function ExperimentDetailRoute() {
  return <ExperimentDetailView experimentId={useParams<{ id: string }>().id} />;
}

function ReportDetailRoute() {
  return (
    <ReportDetailView publicationId={useParams<{ publication_id: string }>().publication_id} />
  );
}

const root = createRootRoute({
  component: Root,
  errorComponent: RootError,
  notFoundComponent: NotFound,
});

const auth = createRoute({
  getParentRoute: () => root,
  id: '_auth',
  component: () => (
    <AuthLayout>
      <Outlet />
    </AuthLayout>
  ),
  errorComponent: AppError,
});

const dashboard = createRoute({
  getParentRoute: () => root,
  id: '_dashboard',
  component: () => (
    <SessionBoundary>
      <WorkspaceAppShell>
        <Outlet />
      </WorkspaceAppShell>
    </SessionBoundary>
  ),
  errorComponent: AppError,
});

interface PageOptions {
  title?: string;
  errorComponent?: ErrorRouteComponent;
  beforeLoad?: (context: { location: ParsedLocation }) => void;
}

// backend/tests/test_browser_errors.py reads the page paths from these calls.
function page(
  parent: AnyRoute,
  path: string,
  component: RouteComponent,
  { title, ...options }: PageOptions = {}
) {
  return createRoute({
    getParentRoute: () => parent,
    path,
    component,
    staticData: { title },
    ...options,
  });
}

// nginx sends `no-referrer` with a direct load of a token page, but after client-side
// navigation the first document's policy holds, and the token is in the query string.
function withoutReferrer(View: RouteComponent): RouteComponent {
  return function TokenPage() {
    return (
      <>
        <meta name="referrer" content="no-referrer" />
        <View />
      </>
    );
  };
}

const analyticsError = { errorComponent: AnalyticsError };

const routeTree = root.addChildren([
  auth.addChildren([
    page(auth, '/demo', DemoEntry, { title: 'Demo · fermPlot' }),
    page(auth, '/forgot-password', ForgotPasswordForm, { title: 'Forgot password · fermPlot' }),
    page(auth, '/invite/accept', withoutReferrer(AcceptInviteForm), {
      title: 'Accept invite · fermPlot',
    }),
    page(auth, '/login', LoginForm, { title: 'Sign in · fermPlot' }),
    page(auth, '/request-access', RequestAccessForm, { title: 'Request access · fermPlot' }),
    page(auth, '/reset-password', withoutReferrer(ResetPasswordForm), {
      title: 'Reset password · fermPlot',
    }),
  ]),
  dashboard.addChildren([
    page(dashboard, '/', DashboardView),
    page(dashboard, '/admin/access-requests', AccessRequestsView),
    page(dashboard, '/analytics', AnalyticsView, analyticsError),
    page(dashboard, '/analytics/compare', CompareRoute, analyticsError),
    page(dashboard, '/artifacts', gated('artifacts', ArtifactsView)),
    page(dashboard, '/artifacts/$id', gated('artifacts', ArtifactDetailRoute)),
    page(dashboard, '/boards', gated('artifacts', BoardsView)),
    page(dashboard, '/boards/$id', gated('artifacts', BoardEditorRoute)),
    page(dashboard, '/data-library', DataLibraryView),
    page(dashboard, '/data-library/metrics', MetricsPage),
    page(dashboard, '/data-library/source-profiles', SourceProfilesView),
    page(dashboard, '/data-library/source-profiles/$id', SourceProfileRoute),
    page(dashboard, '/data-library/source-profiles/$id/batch', BatchRoute, {
      beforeLoad: ({ location }) => {
        if (new URLSearchParams(location.searchStr).getAll('revision').length !== 1) {
          throw notFound();
        }
      },
    }),
    page(dashboard, '/experiments', ExperimentsView),
    page(dashboard, '/experiments/$id', ExperimentDetailRoute),
    page(dashboard, '/reports', gated('reports', ReportsView)),
    page(dashboard, '/reports/$publication_id', gated('reports', ReportDetailRoute)),
    page(dashboard, '/runs', RunsView),
    page(dashboard, '/runs/$id', RunDetailView),
    page(dashboard, '/settings/agent-credentials', gated('agent_access', AgentCredentialsView)),
    page(dashboard, '/templates', gated('artifacts', TemplatesView)),
    page(dashboard, '/upload', UploadView),
  ]),
  createRoute({
    getParentRoute: () => root,
    path: '/dashboard',
    beforeLoad: ({ location }) => {
      throw redirect({ to: '/', search: location.search, replace: true });
    },
  }),
]);

export function createAppRouter(history?: RouterHistory) {
  return createRouter({
    routeTree,
    history,
    parseSearch,
    stringifySearch,
    caseSensitive: true,
    // A page opened for another id starts from fresh state, not the previous id's.
    defaultRemountDeps: ({ params }) => params,
  });
}
