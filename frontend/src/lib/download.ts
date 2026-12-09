export function downloadFile(
  source: Blob | string,
  filename: string,
  revokeAfterMs = 60_000
): void {
  const isBlob = typeof source !== 'string';
  const href = isBlob ? URL.createObjectURL(source) : source;
  if (isBlob) {
    // WebKit can cancel the download if the URL is revoked during the click task.
    setTimeout(() => URL.revokeObjectURL(href), revokeAfterMs);
  }
  const link = document.createElement('a');
  link.href = href;
  link.download = filename;
  // A detached anchor does not fire in every browser.
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
  }
}
