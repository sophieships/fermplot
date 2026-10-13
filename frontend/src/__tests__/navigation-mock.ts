import { beforeEach, vi } from 'vitest';

export const navigation = {
  pathname: '/',
  search: '',
  params: {} as Record<string, string>,
  push: vi.fn(),
  replace: vi.fn(),
};

const router = { push: navigation.push, replace: navigation.replace };
let parsed = { search: '', params: new URLSearchParams() };

export const useRouter = () => router;
export const usePathname = () => navigation.pathname;
export const useParams = () => navigation.params;

// Next returns the same object until the URL changes; a fresh one per render re-runs every
// effect that depends on it.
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
