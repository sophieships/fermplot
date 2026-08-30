// @vitest-environment happy-dom
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useDockedSelectionBar } from '../use-docked-selection-bar';

type Entry = {
  target: Element;
  contentRect: { width: number };
  borderBoxSize: { inlineSize: number; blockSize: number }[];
};
type Callback = (entries: Entry[]) => void;

const observers: { callback: Callback; targets: Element[]; disconnected: boolean }[] = [];

function box(width = 0): HTMLElement {
  const element = document.createElement('div');
  Object.defineProperty(element, 'offsetWidth', { value: width });
  return element;
}

function layout(sizes: Map<Element, number>) {
  act(() => {
    for (const { callback, targets } of observers) {
      callback(
        targets.map((target) => {
          const width = sizes.get(target) ?? 0;
          // The content box is deliberately narrower: the hook must read the border box.
          return {
            target,
            contentRect: { width: Math.max(width - 24, 0) },
            borderBoxSize: [{ inlineSize: width, blockSize: 0 }],
          };
        })
      );
    }
  });
}

beforeEach(() => {
  vi.stubGlobal(
    'ResizeObserver',
    class {
      private readonly record = {
        callback: (() => {}) as Callback,
        targets: [] as Element[],
        disconnected: false,
      };
      constructor(callback: Callback) {
        this.record.callback = callback;
        observers.push(this.record);
      }
      observe(target: Element) {
        this.record.targets.push(target);
      }
      unobserve() {}
      disconnect() {
        this.record.disconnected = true;
      }
    }
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  observers.length = 0;
});

describe('useDockedSelectionBar', () => {
  it('floats where the column holds the bar and the clearance either side', () => {
    const column = box();
    const bar = box();
    const { result } = renderHook(() =>
      useDockedSelectionBar({ current: column }, { current: bar }, 160, true)
    );
    expect(result.current).toBe(false);

    layout(
      new Map([
        [column, 958],
        [bar, 638],
      ])
    );
    expect(result.current).toBe(false);

    layout(
      new Map([
        [column, 957],
        [bar, 638],
      ])
    );
    expect(result.current).toBe(true);
  });

  // The bar's width is not a constant: the count is printed twice and Archive may be there.
  it('docks when the bar grows, in a column that held a narrower one', () => {
    const column = box();
    const bar = box();
    const { result } = renderHook(() =>
      useDockedSelectionBar({ current: column }, { current: bar }, 160, true)
    );
    layout(
      new Map([
        [column, 1000],
        [bar, 638],
      ])
    );
    expect(result.current).toBe(false);

    layout(
      new Map([
        [column, 1000],
        [bar, 690],
      ])
    );
    expect(result.current).toBe(true);
  });

  it('decides from the boxes’ own widths before any observation', () => {
    const columnRef = { current: box(900) };
    const barRef = { current: box(638) };
    const { result } = renderHook(() => useDockedSelectionBar(columnRef, barRef, 160, true));

    expect(result.current).toBe(true);
  });

  it('watches nothing while the bar is not on screen', () => {
    const columnRef = { current: box(900) };
    const barRef = { current: null };
    const { result } = renderHook(() => useDockedSelectionBar(columnRef, barRef, 160, false));

    expect(result.current).toBe(false);
    expect(observers).toHaveLength(0);
  });

  it('stops watching when the caller unmounts', () => {
    const columnRef = { current: box(1200) };
    const barRef = { current: box(638) };
    const { unmount } = renderHook(() => useDockedSelectionBar(columnRef, barRef, 160, true));
    expect(observers.some((observer) => !observer.disconnected)).toBe(true);

    unmount();

    expect(observers.every((observer) => observer.disconnected)).toBe(true);
  });
});
