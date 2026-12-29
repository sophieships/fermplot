import {
  createRootRoute,
  createRoute,
  createRouter,
  type ErrorComponentProps,
  getRouteApi,
  notFound,
  Outlet,
  type RouteComponent,
  type RouterHistory,
  redirect,
  useRouterState,
} from '@tanstack/react-router';
import { type ComponentType, lazy, useEffect } from 'react';
import { CapabilityGate } from '@/components/capability-gate';
import { ErrorFallbackCard, FeatureErrorFallback } from '@/components/feature-error-boundary';
import { NotFound } from '@/components/not-found';
import { QueryProvider } from '@/components/query-provider';
import { SessionBoundary } from '@/components/session-boundary';
import { ThemeProvider } from '@/components/theme-provider';
import { Toaster } from '@/components/ui/sonner';
import { WorkspaceAppShell } from '@/components/workspace-app-shell';
import { AuthLayout } from '@/features/auth/components/auth-layout';
import { asError } from '@/lib/error-utils';
import type { SwitchableCapability } from '@/lib/validation/capabilities.schema';
import {
  BatchSearchSchema,
  CompareSearchSchema,
  DataLibrarySearchSchema,
  ExperimentSearchSchema,
  ExperimentsSearchSchema,
  LoginSearchSchema,
  MetricLibrarySearchSchema,
  ProfileRevisionSearchSchema,
  RunSearchSchema,
  RunsSearchSchema,
  TokenSearchSchema,
  UploadSearchSchema,
} from '@/lib/validation/search.schema';
import { AuthProvider } from '@/providers/auth-provider';

declare module '@tanstack/react-router' {
  interface StaticDataRouteOption {
    title?: string;
  }
  interface Register {
    router: ReturnType<typeof createAppRouter>;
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
const SourceProfileRepairView = lazy(() =>
  import('@/features/source-profiles/source-profile-view').then((module) => ({
    default: module.SourceProfileRepairView,
  }))
);
const BatchView = lazy(() => import('@/features/upload-batch/batch-view'));
const ExperimentsView = lazy(() => import('@/features/experiments/experiments-view'));
const ExperimentDetailView = lazy(() => import('@/features/experiments/experiment-detail-view'));
const ReportsView = lazy(() => import('@/features/reports/reports-view'));
const ReportDetailView = lazy(() => import('@/features/reports/report-detail-view'));
const RunsView = lazy(() => import('@/features/runs/runs-view'));
const RunDetailView = lazy(() => import('@/features/runs/run-detail-view'));
const AgentCredentialsView = lazy(() => import('@/features/settings/agent-credentials-view'));
const WorkspaceAuditLogView = lazy(() =>
  import('@/features/settings/agent-credentials-view').then((module) => ({
    default: module.WorkspaceAuditLogView,
  }))
);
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

function ViewError({ error, reset }: ErrorComponentProps) {
  useEffect(() => {
    console.error(error);
  }, [error]);
  return <FeatureErrorFallback error={asError(error)} reset={reset} featureName="This page" />;
}

function gated(capability: SwitchableCapability, View: ComponentType) {
  return function Gated() {
    return (
      <CapabilityGate capability={capability}>
        <View />
      </CapabilityGate>
    );
  };
}

const artifactRoute = getRouteApi('/_dashboard/artifacts/$id');
const boardRoute = getRouteApi('/_dashboard/boards/$id');
const sourceProfileRoute = getRouteApi('/_dashboard/data-library/source-profiles/$id');
const batchRoute = getRouteApi('/_dashboard/data-library/source-profiles/$id/batch');
const repairRoute = getRouteApi('/_dashboard/data-library/source-profiles/$id/repair');
const experimentRoute = getRouteApi('/_dashboard/experiments/$id');
const reportRoute = getRouteApi('/_dashboard/reports/$publication_id');

function ArtifactDetailRoute() {
  return <ArtifactDetailView artifactId={artifactRoute.useParams().id} />;
}

function BoardEditorRoute() {
  return <BoardEditorView boardId={boardRoute.useParams().id} />;
}

function SourceProfileRoute() {
  const { revision } = sourceProfileRoute.useSearch();
  return (
    <SourceProfileView profileId={sourceProfileRoute.useParams().id} revisionId={revision?.[0]} />
  );
}

function BatchRoute() {
  const { id } = batchRoute.useParams();
  const { revision = [], batch = [] } = batchRoute.useSearch();
  return (
    <BatchView
      profileId={id}
      revisionId={revision[0]}
      batchId={batch.length === 1 ? batch[0] : null}
    />
  );
}

function ProfileRepairRoute() {
  const { id } = repairRoute.useParams();
  const { revision = [] } = repairRoute.useSearch();
  return (
    <SourceProfileRepairView key={`${id}:${revision[0]}`} profileId={id} revisionId={revision[0]} />
  );
}

function ExperimentDetailRoute() {
  return <ExperimentDetailView experimentId={experimentRoute.useParams().id} />;
}

function ReportDetailRoute() {
  return <ReportDetailView publicationId={reportRoute.useParams().publication_id} />;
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

// backend/tests/test_browser_errors.py reads the page paths from these calls. They return
// options rather than the route, so `createRoute` infers the parent and path types.
function page<TParent, const TPath extends string>(
  parent: TParent,
  path: TPath,
  component: RouteComponent,
  { title }: { title?: string } = {}
) {
  return { getParentRoute: () => parent, path, component, staticData: { title } };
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

// The routes are built outside `addChildren`: inside its argument, `createRoute` takes the id
// and path types from the parameter's `AnyRoute`, and every route id widens to `any`.
const authPages = [
  createRoute(page(auth, '/demo', DemoEntry, { title: 'Demo · fermPlot' })),
  createRoute(
    page(auth, '/forgot-password', ForgotPasswordForm, { title: 'Forgot password · fermPlot' })
  ),
  createRoute({
    ...page(auth, '/invite/accept', withoutReferrer(AcceptInviteForm), {
      title: 'Accept invite · fermPlot',
    }),
    validateSearch: TokenSearchSchema,
  }),
  createRoute({
    ...page(auth, '/login', LoginForm, { title: 'Sign in · fermPlot' }),
    validateSearch: LoginSearchSchema,
  }),
  createRoute(
    page(auth, '/request-access', RequestAccessForm, { title: 'Request access · fermPlot' })
  ),
  createRoute({
    ...page(auth, '/reset-password', withoutReferrer(ResetPasswordForm), {
      title: 'Reset password · fermPlot',
    }),
    validateSearch: TokenSearchSchema,
  }),
];

const dashboardPages = [
  createRoute(page(dashboard, '/', DashboardView)),
  createRoute(page(dashboard, '/admin/access-requests', AccessRequestsView)),
  createRoute(page(dashboard, '/analytics', AnalyticsView)),
  createRoute({
    ...page(dashboard, '/analytics/compare', CompareView),
    validateSearch: CompareSearchSchema,
  }),
  createRoute(page(dashboard, '/artifacts', gated('artifacts', ArtifactsView))),
  createRoute(page(dashboard, '/artifacts/$id', gated('artifacts', ArtifactDetailRoute))),
  createRoute(page(dashboard, '/boards', gated('artifacts', BoardsView))),
  createRoute(page(dashboard, '/boards/$id', gated('artifacts', BoardEditorRoute))),
  createRoute({
    ...page(dashboard, '/data-library', DataLibraryView),
    validateSearch: DataLibrarySearchSchema,
  }),
  createRoute({
    ...page(dashboard, '/data-library/metrics', MetricsPage),
    validateSearch: MetricLibrarySearchSchema,
  }),
  createRoute(page(dashboard, '/data-library/source-profiles', SourceProfilesView)),
  createRoute({
    ...page(dashboard, '/data-library/source-profiles/$id', SourceProfileRoute),
    validateSearch: ProfileRevisionSearchSchema,
    beforeLoad: ({ search }) => {
      if (search.revision && search.revision.length !== 1) throw notFound();
    },
  }),
  createRoute({
    ...page(dashboard, '/data-library/source-profiles/$id/batch', BatchRoute),
    validateSearch: BatchSearchSchema,
    beforeLoad: ({ search }) => {
      if (search.revision?.length !== 1) throw notFound();
    },
  }),
  createRoute({
    ...page(dashboard, '/data-library/source-profiles/$id/repair', ProfileRepairRoute),
    validateSearch: ProfileRevisionSearchSchema,
    beforeLoad: ({ search }) => {
      if (search.revision?.length !== 1) throw notFound();
    },
  }),
  createRoute({
    ...page(dashboard, '/experiments', ExperimentsView),
    validateSearch: ExperimentsSearchSchema,
  }),
  createRoute({
    ...page(dashboard, '/experiments/$id', ExperimentDetailRoute),
    validateSearch: ExperimentSearchSchema,
  }),
  createRoute(page(dashboard, '/reports', gated('reports', ReportsView))),
  createRoute(page(dashboard, '/reports/$publication_id', gated('reports', ReportDetailRoute))),
  createRoute({ ...page(dashboard, '/runs', RunsView), validateSearch: RunsSearchSchema }),
  createRoute({ ...page(dashboard, '/runs/$id', RunDetailView), validateSearch: RunSearchSchema }),
  createRoute(
    page(dashboard, '/settings/agent-credentials', gated('agent_access', AgentCredentialsView))
  ),
  createRoute(page(dashboard, '/settings/audit-log', WorkspaceAuditLogView)),
  createRoute(page(dashboard, '/templates', gated('artifacts', TemplatesView))),
  createRoute({ ...page(dashboard, '/upload', UploadView), validateSearch: UploadSearchSchema }),
];

const dashboardRedirect = createRoute({
  getParentRoute: () => root,
  path: '/dashboard',
  beforeLoad: ({ location }) => {
    throw redirect({ to: '/', search: location.search, replace: true });
  },
});

const routeTree = root.addChildren([
  auth.addChildren(authPages),
  dashboard.addChildren(dashboardPages),
  dashboardRedirect,
]);

export function createAppRouter(history?: RouterHistory) {
  return createRouter({
    routeTree,
    history,
    parseSearch,
    stringifySearch,
    caseSensitive: true,
    defaultErrorComponent: ViewError,
    // A page opened for another id starts from fresh state, not the previous id's.
    defaultRemountDeps: ({ params }) => params,
  });
}
