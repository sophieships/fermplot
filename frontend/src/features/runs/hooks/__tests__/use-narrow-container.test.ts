// @vitest-environment happy-dom
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useNarrowContainer } from '../use-narrow-container';

type ResizeCallback = (entries: { contentRect: { width: number } }[]) => void;

const callbacks: ResizeCallback[] = [];
const originalWidth = window.innerWidth;

function resize(width: number) {
  act(() => {
    for (const callback of callbacks) callback([{ contentRect: { width } }]);
  });
}

function viewport(width: number) {
  Object.defineProperty(window, 'innerWidth', { value: width, writable: true });
}

beforeEach(() => {
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback: ResizeCallback) {
        callbacks.push(callback);
      }
      observe() {}
      unobserve() {}
      disconnect() {}
    }
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  callbacks.length = 0;
  viewport(originalWidth);
});

it('answers from the container once measured, whatever the viewport says', () => {
  viewport(1440);
  const ref = { current: document.createElement('div') };
  const { result } = renderHook(() => useNarrowContainer(ref, 640));
  expect(result.current).toBe(false);

  resize(471);
  expect(result.current).toBe(true);

  resize(640);
  expect(result.current).toBe(false);
});
