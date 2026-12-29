// The `dom` project loads this file; a `.test.ts` file that needs these shims imports it.
import './setup.node';
import '@testing-library/jest-dom/vitest';
import { configure } from '@testing-library/react';
import React from 'react';
import { vi } from 'vitest';

global.React = React;

// findBy* and waitFor give up after 1 s by default, and the shared CI runners render up to 13x
// slower than a laptop (see `testTimeout` in vitest.config.ts). 10 s leaves a hung wait
// inside the 20 s test timeout, so it still fails with the query's own message.
configure({ asyncUtilTimeout: 10_000 });

class ObserverMock {
  observe = vi.fn();
  unobserve = vi.fn();
  disconnect = vi.fn();
}

global.ResizeObserver = vi.fn(ObserverMock) as unknown as typeof ResizeObserver;
global.IntersectionObserver = vi.fn(ObserverMock) as unknown as typeof IntersectionObserver;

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

global.requestAnimationFrame = vi.fn((cb) =>
  setTimeout(cb, 0)
) as unknown as typeof requestAnimationFrame;
global.cancelAnimationFrame = vi.fn() as unknown as typeof cancelAnimationFrame;

// The design-system Select (Radix) calls these while opening; happy-dom does not implement them.
Element.prototype.hasPointerCapture ??= () => false;
Element.prototype.setPointerCapture ??= () => undefined;
Element.prototype.releasePointerCapture ??= () => undefined;
Element.prototype.scrollIntoView ??= () => undefined;

window.scrollTo = vi.fn();

for (const name of ['localStorage', 'sessionStorage']) {
  Object.defineProperty(window, name, {
    value: { getItem: vi.fn(), setItem: vi.fn(), removeItem: vi.fn(), clear: vi.fn() },
  });
}

// Do not mock setTimeout/setInterval globally: it interferes with testing-library.
