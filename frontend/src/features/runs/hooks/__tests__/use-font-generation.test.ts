// @vitest-environment happy-dom
import { act, renderHook } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { metricColumnWidth } from '../../lib/metric-column-width';
import { useFontGeneration } from '../use-font-generation';

/** Installs a font set whose loading the test settles by hand. */
function installFonts() {
  const { promise: ready, resolve } = Promise.withResolvers<void>();
  const fonts = Object.assign(new EventTarget(), { ready });
  Object.defineProperty(document, 'fonts', { value: fonts, configurable: true });
  return { fonts, makeReady: () => act(async () => resolve()) };
}

afterEach(() => {
  delete (document as { fonts?: unknown }).fonts;
  document.body.style.fontFamily = '';
});

it('advances once the fonts are ready, and measures again when more of them load', async () => {
  let advance = 8;
  const context = {
    font: '',
    measureText: (text: string) => ({ width: text.length * advance }),
  };
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context as never);
  document.body.style.fontFamily = 'Web Sans';
  const width = () =>
    metricColumnWidth({ name: 'Dissolved O', aggregation: 'max' }, { measure: true });
  const { fonts, makeReady } = installFonts();
  const { result } = renderHook(() => useFontGeneration());
  expect(result.current).toBe(0);

  await makeReady();
  expect(result.current).toBe(1);
  const first = width();
  advance = 10;
  expect(width()).toBe(first);

  act(() => void fonts.dispatchEvent(new Event('loadingdone')));

  expect(result.current).toBe(2);
  expect(width()).toBeGreaterThan(first);
});

it('stops listening when the caller unmounts', () => {
  const { fonts } = installFonts();
  const removed = vi.spyOn(fonts, 'removeEventListener');
  const added = vi.spyOn(fonts, 'addEventListener');
  const { unmount } = renderHook(() => useFontGeneration());

  unmount();

  expect(removed.mock.calls).toEqual(added.mock.calls);
  expect(added).toHaveBeenCalledOnce();
});
