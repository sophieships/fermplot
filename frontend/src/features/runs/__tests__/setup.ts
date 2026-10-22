import '@testing-library/jest-dom';
import React from 'react';
import { vi } from 'vitest';

global.React = React;

global.fetch = vi.fn((input: RequestInfo | URL) => {
  const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
  return Promise.reject(
    new Error(`Unexpected fetch to "${url}". Mock fetch or the relevant API seam in this test.`)
  );
});

global.ResizeObserver = vi.fn(
  class {
    observe = vi.fn();
    unobserve = vi.fn();
    disconnect = vi.fn();
  }
) as unknown as typeof ResizeObserver;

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

global.IntersectionObserver = vi.fn(
  class {
    observe = vi.fn();
    unobserve = vi.fn();
    disconnect = vi.fn();
  }
) as unknown as typeof IntersectionObserver;

global.requestAnimationFrame = vi.fn((cb) =>
  setTimeout(cb, 0)
) as unknown as typeof requestAnimationFrame;
global.cancelAnimationFrame = vi.fn() as unknown as typeof cancelAnimationFrame;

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
