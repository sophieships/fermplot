import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { clearMetricColumnWidthCache } from '../../lib/metric-column-width';
import { useMeasuredColumnWidths } from '../use-measured-column-widths';

vi.mock('../../lib/metric-column-width', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/metric-column-width')>()),
  clearMetricColumnWidthCache: vi.fn(),
}));

/** A stand-in for `document.fonts`: `ready` resolves when the test says, and `loadingdone`
 * fires when the test says. The test DOM has no FontFaceSet of its own. */
function installFonts() {
  let resolveReady: () => void = () => {};
  const ready = new Promise<void>((resolve) => {
    resolveReady = resolve;
  });
  const listeners = new Map<string, Set<() => void>>();
  const fonts = {
    ready,
    addEventListener: (type: string, listener: () => void) => {
      listeners.set(type, (listeners.get(type) ?? new Set()).add(listener));
    },
    removeEventListener: (type: string, listener: () => void) => {
      listeners.get(type)?.delete(listener);
    },
    fire: (type: string) => {
      for (const listener of listeners.get(type) ?? []) listener();
    },
    listenerCount: (type: string) => listeners.get(type)?.size ?? 0,
  };
  Object.defineProperty(document, 'fonts', { value: fonts, configurable: true });
  return { fonts, resolveReady };
}

afterEach(() => {
  delete (document as { fonts?: unknown }).fonts;
  vi.clearAllMocks();
});

describe('useMeasuredColumnWidths', () => {
  it('is 0 until the fonts are ready, then 1', async () => {
    const { resolveReady } = installFonts();
    const { result } = renderHook(() => useMeasuredColumnWidths());

    expect(result.current).toBe(0);

    await act(async () => {
      resolveReady();
      await Promise.resolve();
    });
    expect(result.current).toBe(1);
    expect(clearMetricColumnWidthCache).not.toHaveBeenCalled();
  });

  // A face arriving later was not the face the cache was measured against.
  it('empties the width cache and advances when more fonts finish loading', async () => {
    const { fonts, resolveReady } = installFonts();
    const { result } = renderHook(() => useMeasuredColumnWidths());
    await act(async () => {
      resolveReady();
      await Promise.resolve();
    });

    act(() => fonts.fire('loadingdone'));

    expect(clearMetricColumnWidthCache).toHaveBeenCalledOnce();
    expect(result.current).toBe(2);
  });

  it('stops listening when the caller unmounts', () => {
    const { fonts } = installFonts();
    const { unmount } = renderHook(() => useMeasuredColumnWidths());
    expect(fonts.listenerCount('loadingdone')).toBe(1);

    unmount();

    expect(fonts.listenerCount('loadingdone')).toBe(0);
  });

  // The server and the test DOM: no FontFaceSet, so the widths stay unmeasured.
  it('stays 0 where the document has no fonts', () => {
    const { result } = renderHook(() => useMeasuredColumnWidths());

    expect(result.current).toBe(0);
  });
});
