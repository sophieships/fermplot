// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  readStored,
  readStoredJson,
  removeSignedInStorage,
  signedInStorageKey,
  writeStored,
  writeStoredJson,
} from '../storage';

// features/runs/__tests__/setup.ts (wired in vitest.config.ts) mocks localStorage globally.
const storage = {
  getItem: vi.mocked(localStorage.getItem),
  setItem: vi.mocked(localStorage.setItem),
};

describe('browser storage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });

  it('answers with the default when storage is unavailable', () => {
    storage.getItem.mockImplementation(() => {
      throw new DOMException('The operation is insecure.', 'SecurityError');
    });
    storage.setItem.mockImplementation(() => {
      throw new DOMException('The quota has been exceeded.', 'QuotaExceededError');
    });

    expect(readStored('runs_density')).toBeNull();
    expect(readStoredJson('runs_columns')).toBeNull();
    expect(() => writeStored('runs_density', 'compact')).not.toThrow();
    expect(() => writeStoredJson('runs_columns', ['metric:od:last'])).not.toThrow();
  });

  it('reads back what it wrote, and answers null for a value it cannot parse', () => {
    writeStoredJson('runs_columns', ['metric:od:last']);
    expect(storage.setItem).toHaveBeenCalledWith('runs_columns', '["metric:od:last"]');

    storage.getItem.mockReturnValue('["metric:od:last"]');
    expect(readStoredJson('runs_columns')).toEqual(['metric:od:last']);

    storage.getItem.mockReturnValue('{not json');
    expect(readStoredJson('runs_columns')).toBeNull();
  });
});

describe('signed-in history', () => {
  it('keeps one list per principal and workspace, and sign-out removes every one of them', () => {
    const store = new Map<string, string>([
      ['fermplot.signed-in.alice:ws-1.palette.recent', '[{"label":"Run A","href":"/runs/a"}]'],
      ['fermplot.signed-in.bob:ws-2.compare.recent-cohorts', '[]'],
      ['runs_density', 'compact'],
    ]);
    const fake = {
      get length() {
        return store.size;
      },
      key: (index: number) => [...store.keys()][index] ?? null,
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => void store.set(key, value),
      removeItem: (key: string) => void store.delete(key),
    };
    const original = Object.getOwnPropertyDescriptor(window, 'localStorage');
    Object.defineProperty(window, 'localStorage', { value: fake, configurable: true });
    try {
      expect(signedInStorageKey('alice:ws-1', 'palette.recent')).toBe(
        'fermplot.signed-in.alice:ws-1.palette.recent'
      );
      expect(readStoredJson(signedInStorageKey('carol:ws-1', 'palette.recent'))).toBeNull();

      removeSignedInStorage();

      expect([...store.keys()]).toEqual(['runs_density']);
    } finally {
      if (original) Object.defineProperty(window, 'localStorage', original);
    }
  });
});
