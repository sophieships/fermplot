import '@testing-library/jest-dom/vitest';
import { configure } from '@testing-library/react';
import React from 'react';
import { beforeEach, vi } from 'vitest';
import { setAuthMode } from '@/lib/auth-mode';

global.React = React;

beforeEach(() => setAuthMode('disabled'));

// findBy* and waitFor give up after 1 s by default, and the shared CI runners render up to 13x
// slower than a laptop (see `testTimeout` in vitest.config.ts). 10 s leaves a hung wait
// inside the 20 s test timeout, so it still fails with the query's own message.
configure({ asyncUtilTimeout: 10_000 });

global.fetch = vi.fn((input: RequestInfo | URL) => {
  const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
  return Promise.reject(
    new Error(`Unexpected fetch to "${url}". Mock fetch or the relevant API seam in this test.`)
  );
});

class ObserverMock {
  observe = vi.fn();
  unobserve = vi.fn();
  disconnect = vi.fn();
}

global.ResizeObserver = vi.fn(ObserverMock) as unknown as typeof ResizeObserver;

// A test file may opt into `// @vitest-environment node`; this setup still loads there,
// so everything that touches `window` is guarded.
const hasWindow = typeof window !== 'undefined';

if (hasWindow)
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });

global.IntersectionObserver = vi.fn(ObserverMock) as unknown as typeof IntersectionObserver;

global.requestAnimationFrame = vi.fn((cb) =>
  setTimeout(cb, 0)
) as unknown as typeof requestAnimationFrame;
global.cancelAnimationFrame = vi.fn() as unknown as typeof cancelAnimationFrame;

// The design-system Select (Radix) calls these while opening; happy-dom does not implement them.
if (typeof Element !== 'undefined') {
  Element.prototype.hasPointerCapture ??= () => false;
  Element.prototype.setPointerCapture ??= () => undefined;
  Element.prototype.releasePointerCapture ??= () => undefined;
  Element.prototype.scrollIntoView ??= () => undefined;
}

if (hasWindow) window.scrollTo = vi.fn();

const localStorageMock = {
  getItem: vi.fn(),
  setItem: vi.fn(),
  removeItem: vi.fn(),
  clear: vi.fn(),
};
if (hasWindow)
  Object.defineProperty(window, 'localStorage', {
    value: localStorageMock,
  });

const sessionStorageMock = {
  getItem: vi.fn(),
  setItem: vi.fn(),
  removeItem: vi.fn(),
  clear: vi.fn(),
};
if (hasWindow)
  Object.defineProperty(window, 'sessionStorage', {
    value: sessionStorageMock,
  });

// Do not mock setTimeout/setInterval globally: it interferes with testing-library.

export function resetAllMocks() {
  vi.clearAllMocks();
  localStorageMock.getItem.mockClear();
  localStorageMock.setItem.mockClear();
  localStorageMock.removeItem.mockClear();
  localStorageMock.clear.mockClear();
  sessionStorageMock.getItem.mockClear();
  sessionStorageMock.setItem.mockClear();
  sessionStorageMock.removeItem.mockClear();
  sessionStorageMock.clear.mockClear();
}
