// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { blockSessionStorage, fakeStorage, sessionStore } from '@/__tests__/session-storage';
import {
  readSessionJson,
  readStored,
  readStoredJson,
  removeSession,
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

  it('never reads back, on this page or the next, a tab value the tab refused to replace', () => {
    const tab = sessionStore();
    writeSessionJson('held', { key: 'old' });
    expect(readSessionJson('held')).toEqual({ key: 'old' });

    vi.mocked(sessionStorage.setItem).mockImplementation(() => {
      throw new DOMException('The quota has been exceeded.', 'QuotaExceededError');
    });
    writeSessionJson('held', { key: 'new' });
    expect(readSessionJson('held')).toEqual({ key: 'new' });
    expect(tab.has('held')).toBe(false);
  });

  it('keeps for the rest of the page what this tab refuses to store or remove', () => {
    const tab = sessionStore();
    const held = signedInStorageKey('alice:ws-1', 'command.things.make.t1');
    writeSessionJson(held, { key: 'old' });

    blockSessionStorage();
    writeSessionJson(held, { key: 'new' });
    expect(readSessionJson(held)).toEqual({ key: 'new' });
    removeSession(held);
    expect(readSessionJson(held)).toBeNull();
    writeSessionJson(held, { key: 'newer' });
    expect(tab.get(held)).toBe('{"key":"old"}');

    removeSignedInStorage();
    expect(readSessionJson(held)).toBeNull();
  });
});

describe('signed-in history', () => {
  it('keeps one list per principal and workspace; a sign-in removes the others, sign-out every one', () => {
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
    Object.defineProperty(window, 'localStorage', {
      value: fakeStorage(store),
      configurable: true,
    });
    Object.defineProperty(window, 'sessionStorage', {
      value: fakeStorage(tab),
      configurable: true,
    });
    try {
      expect(signedInStorageKey('alice:ws-1', 'palette.recent')).toBe(
        'fermplot.signed-in.alice:ws-1.palette.recent'
      );
      expect(readStoredJson(signedInStorageKey('carol:ws-1', 'palette.recent'))).toBeNull();

      removeSignedInStorage('alice');
      expect([...store.keys()]).toEqual([
        'fermplot.signed-in.alice:ws-1.palette.recent',
        'runs_density',
      ]);
      expect(tab.size).toBe(2);

      removeSignedInStorage();

      expect([...store.keys()]).toEqual(['runs_density']);
      expect([...tab.keys()]).toEqual(['other-tab-state']);
    } finally {
      if (original) Object.defineProperty(window, 'localStorage', original);
      if (originalTab) Object.defineProperty(window, 'sessionStorage', originalTab);
    }
  });
});
