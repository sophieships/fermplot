import { createElement } from 'react';
import { beforeEach, vi } from 'vitest';
import type { Router } from '@/lib/navigation';

const actual = await vi.importActual<typeof import('@/lib/navigation')>('@/lib/navigation');
export const { dynamic } = actual;

export function Link({ href, onClick, ...anchor }: Parameters<typeof actual.Link>[0]) {
  delete anchor.prefetch;
  return createElement('a', {
    ...anchor,
    href,
    onClick: (event: React.MouseEvent<HTMLAnchorElement>) => {
      onClick?.(event);
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey) return;
      event.preventDefault();
      navigation.push(href);
    },
  });
}

export const navigation = {
  pathname: '/',
  search: '',
  params: {} as Record<string, string>,
  push: vi.fn(),
  replace: vi.fn(),
};

const router: Router = { push: navigation.push, replace: navigation.replace };
let parsed = { search: '', params: new URLSearchParams() };

export const useRouter = () => router;
export const usePathname = () => navigation.pathname;
export const useParams = () => navigation.params;

// The wrapper returns the same object until the URL changes; a fresh one per render re-runs
// every effect that depends on it.
export function useSearchParams() {
  if (parsed.search !== navigation.search) {
    parsed = { search: navigation.search, params: new URLSearchParams(navigation.search) };
  }
  return parsed.params;
}

beforeEach(() => {
  navigation.pathname = '/';
  navigation.search = '';
  navigation.params = {};
  navigation.push.mockReset();
  navigation.replace.mockReset();
});
