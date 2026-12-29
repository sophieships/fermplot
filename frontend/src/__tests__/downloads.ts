import { onTestFinished, vi } from 'vitest';

interface Download {
  filename: string;
  /** The saved blob, or the data URL when the source was one. */
  source: Blob | string;
}

/** Records the files the running test saves, at the anchor click that starts each download. */
export function captureDownloads(): Download[] {
  const downloads: Download[] = [];
  const blobs = new Map<string, Blob>();
  const create = vi.spyOn(URL, 'createObjectURL').mockImplementation((source) => {
    const href = `blob:test-${blobs.size}`;
    if (source instanceof Blob) blobs.set(href, source);
    return href;
  });
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement
  ) {
    const href = this.getAttribute('href') ?? '';
    downloads.push({ filename: this.download, source: blobs.get(href) ?? href });
  });
  onTestFinished(() => {
    create.mockRestore();
    click.mockRestore();
  });
  return downloads;
}
