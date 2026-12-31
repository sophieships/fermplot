import {
  Uint8ArrayReader,
  Uint8ArrayWriter,
  ZipWriter,
  type ZipWriterAddDataOptions,
} from '@zip.js/zip.js';

export async function archive(
  entries: [string, string, ZipWriterAddDataOptions?][],
  name = 'drop.zip'
) {
  const writer = new ZipWriter(new Uint8ArrayWriter(), { useWebWorkers: false, level: 0 });
  for (const [path, content, options] of entries) {
    await writer.add(path, new Uint8ArrayReader(new TextEncoder().encode(content)), options);
  }
  return new File([new Uint8Array(await writer.close())], name, { type: 'application/zip' });
}
