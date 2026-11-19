import { vi } from 'vitest';

const storage = () => ({
  getItem: vi.mocked(window.sessionStorage.getItem),
  setItem: vi.mocked(window.sessionStorage.setItem),
  removeItem: vi.mocked(window.sessionStorage.removeItem),
});

/** Backs the shared setup's `sessionStorage` mock, which stores nothing, with a fresh map. */
export function sessionStore(): Map<string, string> {
  const store = new Map<string, string>();
  const { getItem, setItem, removeItem } = storage();
  getItem.mockImplementation((key) => store.get(key) ?? null);
  setItem.mockImplementation((key, value) => void store.set(key, value));
  removeItem.mockImplementation((key) => void store.delete(key));
  return store;
}

/** Makes every `sessionStorage` call throw, as private windows and blocked site data do. */
export function blockSessionStorage(): void {
  const blocked = () => {
    throw new DOMException('The operation is insecure.', 'SecurityError');
  };
  const { getItem, setItem, removeItem } = storage();
  getItem.mockImplementation(blocked);
  setItem.mockImplementation(blocked);
  removeItem.mockImplementation(blocked);
}

/** A whole `Storage` over `store`, for code that walks every key. */
export function fakeStorage(store: Map<string, string>) {
  return {
    get length() {
      return store.size;
    },
    key: (index: number) => [...store.keys()][index] ?? null,
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => void store.set(key, value),
    removeItem: (key: string) => void store.delete(key),
    clear: () => store.clear(),
  };
}

/** Runs `body` with this tab's `sessionStorage` replaced by a whole one over `tab`. */
export async function withTabStorage<T>(
  tab: Map<string, string>,
  body: () => Promise<T> | T
): Promise<T> {
  const original = Object.getOwnPropertyDescriptor(window, 'sessionStorage');
  Object.defineProperty(window, 'sessionStorage', { value: fakeStorage(tab), configurable: true });
  try {
    return await body();
  } finally {
    if (original) Object.defineProperty(window, 'sessionStorage', original);
  }
}
