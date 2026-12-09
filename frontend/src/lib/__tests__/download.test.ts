// @vitest-environment happy-dom
import { afterEach, expect, it, vi } from 'vitest';
import { downloadFile } from '../download';

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it.each([
  { delay: undefined, grace: 60_000 },
  { delay: 1_000, grace: 1_000 },
])('clicks a named anchor and revokes the object URL after $grace ms', ({ delay, grace }) => {
  vi.useFakeTimers();
  const blob = new Blob(['report']);
  const objectUrl = 'blob:report';
  const create = vi.spyOn(URL, 'createObjectURL').mockReturnValue(objectUrl);
  const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement
  ) {
    expect(this.isConnected).toBe(true);
    expect(this.download).toBe('report');
    expect(this.getAttribute('href')).toBe(objectUrl);
  });

  downloadFile(blob, 'report', delay);

  expect(create).toHaveBeenCalledWith(blob);
  expect(click).toHaveBeenCalledOnce();
  expect(document.querySelector('a[download]')).toBeNull();
  vi.advanceTimersByTime(grace - 1);
  expect(revoke).not.toHaveBeenCalled();
  vi.advanceTimersByTime(1);
  expect(revoke).toHaveBeenCalledExactlyOnceWith(objectUrl);
});

it('removes a data URL anchor when the click fails', () => {
  const png = 'data:image/png;base64,AAAA';
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement
  ) {
    expect(this.getAttribute('href')).toBe(png);
    throw new Error('download blocked');
  });

  expect(() => downloadFile(png, 'chart.png')).toThrow('download blocked');
  expect(document.querySelector('a[download]')).toBeNull();
});
