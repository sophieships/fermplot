// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { sessionStore } from '@/__tests__/session-storage';
import {
  readSessionJson,
  readStored,
  readStoredJson,
  removeSignedInStorage,
  signedInStorageKey,
  writeSessionJson,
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

  it('drops a tab value it cannot replace, so the old one is never read back', () => {
    sessionStore();
    writeSessionJson('held', { key: 'old' });
    expect(readSessionJson('held')).toEqual({ key: 'old' });

    vi.mocked(sessionStorage.setItem).mockImplementation(() => {
      throw new DOMException('The quota has been exceeded.', 'QuotaExceededError');
    });
    writeSessionJson('held', { key: 'new' });
    expect(readSessionJson('held')).toBeNull();
  });
});

function fakeStorage(store: Map<string, string>) {
  return {
    get length() {
      return store.size;
    },
    key: (index: number) => [...store.keys()][index] ?? null,
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => void store.set(key, value),
    removeItem: (key: string) => void store.delete(key),
  };
}

describe('signed-in history', () => {
  it('keeps one list per principal and workspace, and sign-out removes every one of them', () => {
    const store = new Map<string, string>([
      ['fermplot.signed-in.alice:ws-1.palette.recent', '[{"label":"Run A","href":"/runs/a"}]'],
      ['fermplot.signed-in.bob:ws-2.compare.recent-cohorts', '[]'],
      ['runs_density', 'compact'],
    ]);
    const tab = new Map<string, string>([
      ['fermplot.signed-in.alice:ws-1.command.source_files.batch.r1', '{"key":"k"}'],
      ['other-tab-state', '1'],
    ]);
    const original = Object.getOwnPropertyDescriptor(window, 'localStorage');
    const originalTab = Object.getOwnPropertyDescriptor(window, 'sessionStorage');
    Object.defineProperty(window, 'localStorage', { value: fakeStorage(store), configurable: true });
    Object.defineProperty(window, 'sessionStorage', { value: fakeStorage(tab), configurable: true });
    try {
      expect(signedInStorageKey('alice:ws-1', 'palette.recent')).toBe(
        'fermplot.signed-in.alice:ws-1.palette.recent'
      );
      expect(readStoredJson(signedInStorageKey('carol:ws-1', 'palette.recent'))).toBeNull();

      removeSignedInStorage();

      expect([...store.keys()]).toEqual(['runs_density']);
      expect([...tab.keys()]).toEqual(['other-tab-state']);
    } finally {
      if (original) Object.defineProperty(window, 'localStorage', original);
      if (originalTab) Object.defineProperty(window, 'sessionStorage', originalTab);
    }
  });
});
