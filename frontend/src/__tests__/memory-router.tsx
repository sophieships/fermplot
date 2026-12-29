import {
  createMemoryHistory,
  type RouteIds,
  RouterContextProvider,
  RouterProvider,
  useRouterState,
} from '@tanstack/react-router';
import { type RenderOptions, type RenderResult, render } from '@testing-library/react';
import { Fragment, type ReactElement, type ReactNode } from 'react';
import { createAppRouter } from '@/router';
import { type TestAuth, TestAuthProvider } from './test-auth';

export type AppRouter = ReturnType<typeof createAppRouter>;
type AppRouteId = RouteIds<AppRouter['routeTree']>;

export function createTestRouter(url: string): AppRouter {
  return createAppRouter(createMemoryHistory({ initialEntries: [url] }));
}

export function renderAppAt(url: string): AppRouter {
  const router = createTestRouter(url);
  render(<RouterProvider router={router} />);
  return router;
}

/** The app's router, loaded at `url`, with back and forward reloading it as the app's does. */
export async function routerAt(url: string): Promise<AppRouter> {
  const router = createTestRouter(url);
  router.history.subscribe(() => void router.load());
  await router.load();
  return router;
}

/**
 * A `wrapper` that draws its children in `router`'s context, inside `Providers`, while `route`
 * stays matched, as the app's route tree would: leaving it unmounts them, and opening it for
 * other params remounts them (`defaultRemountDeps`). `route` defaults to the page the router
 * was loaded at; a layout's id keeps them mounted across its pages. `auth` is the signed-in user.
 */
export function inRouter(
  router: AppRouter,
  Providers?: RenderOptions['wrapper'],
  route: string | undefined = router.state.matches.at(-1)?.routeId,
  auth?: TestAuth
) {
  function WhileMatched({ children }: { children: ReactNode }) {
    const params = useRouterState({
      router,
      select: (state) => {
        const match = state.matches.find((candidate) => candidate.routeId === route);
        return match ? JSON.stringify(match._strictParams) : null;
      },
    });
    return params === null ? null : <Fragment key={params}>{children}</Fragment>;
  }
  return function RouterWrapper({ children }: { children: ReactNode }) {
    const page = <WhileMatched>{children}</WhileMatched>;
    return (
      <RouterContextProvider router={router}>
        <TestAuthProvider auth={auth}>
          {Providers ? <Providers>{page}</Providers> : page}
        </TestAuthProvider>
      </RouterContextProvider>
    );
  };
}

export type RenderAtOptions = RenderOptions & { route?: AppRouteId; auth?: TestAuth };

export async function renderAt(
  url: string,
  ui: ReactElement,
  { wrapper, route, auth, ...options }: RenderAtOptions = {}
): Promise<RenderResult & { router: AppRouter }> {
  const router = await routerAt(url);
  return { ...render(ui, { ...options, wrapper: inRouter(router, wrapper, route, auth) }), router };
}
