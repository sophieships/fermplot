import '@testing-library/jest-dom';
import React from 'react';
import { vi } from 'vitest';

// Make React globally available
global.React = React;

global.fetch = vi.fn((input: RequestInfo | URL) => {
  const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
  return Promise.reject(
    new Error(`Unexpected fetch to "${url}". Mock fetch or the relevant API seam in this test.`)
  );
});

// Global test setup configuration. There is no table mock here any more: the runs table
// is a semantic `<table>`, so the suites assert on the real DOM the browser gets.

// Mock ResizeObserver
global.ResizeObserver = vi.fn().mockImplementation(() => ({
  observe: vi.fn(),
  unobserve: vi.fn(),
  disconnect: vi.fn(),
}));

// A test file may opt into `// @vitest-environment node` (the middleware runs
// there and happy-dom drops the `cookie` header); this setup still loads for
// it, so everything that touches `window` is guarded.
const hasWindow = typeof window !== 'undefined';

// Mock window.matchMedia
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

// Mock IntersectionObserver
global.IntersectionObserver = vi.fn().mockImplementation(() => ({
  observe: vi.fn(),
  unobserve: vi.fn(),
  disconnect: vi.fn(),
}));

// Mock requestAnimationFrame
global.requestAnimationFrame = vi.fn((cb) =>
  setTimeout(cb, 0)
) as unknown as typeof requestAnimationFrame;
global.cancelAnimationFrame = vi.fn() as unknown as typeof cancelAnimationFrame;

// Mock scrollTo
if (hasWindow) window.scrollTo = vi.fn();

// Mock console methods to reduce test noise (optional)
// vi.spyOn(console, 'warn').mockImplementation(() => {});
// vi.spyOn(console, 'error').mockImplementation(() => {});

// Mock localStorage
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

// Mock sessionStorage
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

// Don't mock setTimeout/setInterval globally as it interferes with testing-library
// Individual tests can mock them if needed

// Export cleanup function for tests that need it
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
