// @vitest-environment happy-dom
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useNarrowContainer } from '../use-narrow-container';

type ResizeCallback = (entries: { contentRect: { width: number } }[]) => void;

const callbacks: ResizeCallback[] = [];
const observers: { disconnected: boolean }[] = [];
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
      disconnected = false;
      constructor(callback: ResizeCallback) {
        callbacks.push(callback);
        observers.push(this);
      }
      observe() {}
      unobserve() {}
      disconnect() {
        this.disconnected = true;
      }
    }
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  callbacks.length = 0;
  observers.length = 0;
  viewport(originalWidth);
});

describe('useNarrowContainer', () => {
  // The test DOM lays nothing out, so the element reports 0 and the viewport answers.
  it('answers from the viewport until the container has a width', () => {
    viewport(375);
    const ref = { current: document.createElement('div') };
    const { result } = renderHook(() => useNarrowContainer(ref, 640));

    expect(result.current).toBe(true);

    resize(0);
    expect(result.current).toBe(true);
  });

  // The seed: a laid-out element answers on the first committed render, before any
  // observer notification, so a column is never painted and then dropped.
  it('answers from the element’s own width on the first render', () => {
    viewport(1440);
    const element = document.createElement('div');
    Object.defineProperty(element, 'clientWidth', { value: 471 });
    const ref = { current: element };
    const { result } = renderHook(() => useNarrowContainer(ref, 640));

    expect(result.current).toBe(true);
    expect(callbacks.length).toBeGreaterThan(0);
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

  // The observer reports every frame of a sidebar animation; the hook stores the answer,
  // so a run of frames that do not change it costs the caller at most the one render
  // React spends confirming the state is unchanged, not one per frame.
  it('renders the caller only when the answer changes', () => {
    viewport(1440);
    const ref = { current: document.createElement('div') };
    let renders = 0;
    renderHook(() => {
      renders += 1;
      return useNarrowContainer(ref, 640);
    });
    resize(1100);
    const settled = renders;

    resize(1000);
    resize(900);
    resize(800);
    resize(700);
    expect(renders - settled).toBeLessThanOrEqual(1);

    const beforeChange = renders;
    resize(500);
    expect(renders).toBeGreaterThan(beforeChange);
  });

  it('stops observing when the caller unmounts', () => {
    const ref = { current: document.createElement('div') };
    const { unmount } = renderHook(() => useNarrowContainer(ref, 640));

    expect(observers.length).toBeGreaterThan(0);
    expect(observers.some((observer) => !observer.disconnected)).toBe(true);

    unmount();

    expect(observers.every((observer) => observer.disconnected)).toBe(true);
  });

  it('observes nothing for a ref that is not attached', () => {
    viewport(1440);
    const ref = { current: null };
    const { result } = renderHook(() => useNarrowContainer(ref, 640));

    expect(result.current).toBe(false);
    expect(callbacks).toHaveLength(0);
  });
});
