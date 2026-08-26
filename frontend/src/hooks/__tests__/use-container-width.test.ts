import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useContainerWidth } from '../use-container-width';

type ResizeCallback = (entries: { contentRect: { width: number } }[]) => void;

/** A ResizeObserver the test drives by hand: nothing fires until `resize` is called. */
class FakeResizeObserver {
  static instances: FakeResizeObserver[] = [];
  observed: Element[] = [];
  disconnected = false;

  constructor(private readonly callback: ResizeCallback) {
    FakeResizeObserver.instances.push(this);
  }

  observe(element: Element) {
    this.observed.push(element);
  }

  unobserve() {}

  disconnect() {
    this.disconnected = true;
  }

  resize(width: number) {
    this.callback([{ contentRect: { width } }]);
  }
}

afterEach(() => {
  FakeResizeObserver.instances = [];
  vi.unstubAllGlobals();
});

describe('useContainerWidth', () => {
  it('is undefined until the element has been measured, then follows it', () => {
    vi.stubGlobal('ResizeObserver', FakeResizeObserver);
    const element = document.createElement('div');

    const { result } = renderHook(() => useContainerWidth({ current: element }));

    expect(result.current).toBeUndefined();
    const [observer] = FakeResizeObserver.instances;
    expect(observer.observed).toEqual([element]);

    act(() => observer.resize(471));
    expect(result.current).toBe(471);

    act(() => observer.resize(1128));
    expect(result.current).toBe(1128);
  });

  it('stops observing when the caller unmounts', () => {
    vi.stubGlobal('ResizeObserver', FakeResizeObserver);
    const { unmount } = renderHook(() =>
      useContainerWidth({ current: document.createElement('div') })
    );

    unmount();

    expect(FakeResizeObserver.instances[0].disconnected).toBe(true);
  });

  // The server has no ResizeObserver and neither does the hydrating client's first
  // effect-less render; a caller falling back to the viewport there is the whole design.
  it('stays undefined with nothing to observe', () => {
    vi.stubGlobal('ResizeObserver', FakeResizeObserver);
    const { result } = renderHook(() => useContainerWidth({ current: null }));

    expect(result.current).toBeUndefined();
    expect(FakeResizeObserver.instances).toHaveLength(0);
  });
});
