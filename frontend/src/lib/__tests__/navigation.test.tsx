import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  RouterProvider,
} from '@tanstack/react-router';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { Link, type Router, usePathname, useRouter, useSearchParams } from '@/lib/navigation';
import { parseSearch, stringifySearch } from '@/router';

const seen = { routers: [] as Router[], searchParams: [] as URLSearchParams[] };

function Probe() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [, setRenders] = useState(0);
  seen.routers.push(router);
  seen.searchParams.push(searchParams);
  return (
    <>
      <p>{usePathname()}</p>
      <p data-testid="q">{JSON.stringify(searchParams.getAll('q'))}</p>
      <Link href="/runs/abc?tab=data">Run</Link>
      <button type="button" onClick={() => setRenders((count) => count + 1)}>
        Render again
      </button>
    </>
  );
}

function renderAt(path: string) {
  const root = createRootRoute({ component: Outlet });
  const routeTree = root.addChildren(
    ['/', '/runs/$id'].map((path) =>
      createRoute({ getParentRoute: () => root, path, component: Probe })
    )
  );
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: [path] }),
    parseSearch,
    stringifySearch,
  });
  render(<RouterProvider router={router} />);
  return router;
}

async function settle() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

afterEach(() => {
  cleanup();
  seen.routers = [];
  seen.searchParams = [];
});

describe('navigation wrapper', () => {
  it('follows a plain link click inside the app', async () => {
    const router = renderAt('/');
    fireEvent.click(await screen.findByRole('link', { name: 'Run' }));

    expect(await screen.findByText('/runs/abc')).toBeInTheDocument();
    expect(router.state.location.href).toBe('/runs/abc?tab=data');
  });

  it('leaves a modifier click to the browser', async () => {
    const router = renderAt('/');
    const link = await screen.findByRole('link', { name: 'Run' });
    // Stands in for the browser, which happy-dom would otherwise imitate by following the link.
    const browserDefault = (event: Event) => event.preventDefault();
    document.addEventListener('click', browserDefault);

    fireEvent.click(link, { metaKey: true });
    fireEvent.click(link, { ctrlKey: true });
    fireEvent.click(link, { button: 1 });
    await settle();

    document.removeEventListener('click', browserDefault);
    expect(router.state.location.href).toBe('/');
  });

  it('keeps search values as the raw strings in the URL', async () => {
    const router = renderAt('/?q=123&q=0042&flag=');

    expect(await screen.findByTestId('q')).toHaveTextContent('["123","0042"]');
    expect(router.state.location.search).toEqual({ q: ['123', '0042'], flag: '' });
    expect(router.state.location.href).toBe('/?q=123&q=0042&flag=');

    act(() => seen.routers[0].push('/?q=true'));
    await screen.findByText('["true"]');
    expect(router.state.location.href).toBe('/?q=true');
  });

  it('resolves a search-only href against the current page', async () => {
    const router = renderAt('/runs/abc');
    await screen.findByText('/runs/abc');

    act(() => seen.routers[0].replace('?tab=data'));

    await settle();
    expect(router.state.location.href).toBe('/runs/abc?tab=data');
  });

  it('hands out one router, and one search object per search string', async () => {
    renderAt('/?q=1');
    await screen.findByText('["1"]');
    const latestSearch = () => seen.searchParams[seen.searchParams.length - 1];
    const firstSearch = latestSearch();
    const renders = seen.searchParams.length;

    fireEvent.click(screen.getByRole('button', { name: 'Render again' }));
    expect(seen.searchParams.length).toBeGreaterThan(renders);
    expect(latestSearch()).toBe(firstSearch);

    act(() => seen.routers[0].push('/?q=2'));
    await screen.findByText('["2"]');
    expect(latestSearch()).not.toBe(firstSearch);
    expect(new Set(seen.routers).size).toBe(1);
  });
});
