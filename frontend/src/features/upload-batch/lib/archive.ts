import { BlobReader, type Entry, type FileEntry, ZipReader } from '@zip.js/zip.js';
import { logError } from '@/lib/error-utils';
import { importText } from '@/lib/import-message';

const MIB = 1024 * 1024;
const MAX_ENTRIES = 1000;
const MAX_MEMBER = 50 * MIB;
const MAX_TOTAL = 128 * MIB;
const MAX_RATIO = 100;

export type ArchiveItem<T = File> = { path: string; file: T } | { path: string; error: string };

function refusal(entry: Entry): string | null {
  const path = entry.filename;
  if (
    !path ||
    path.startsWith('/') ||
    path.includes('\\') ||
    path.includes('\0') ||
    path.split('/').includes('..') ||
    /^[a-z]:/i.test(path)
  )
    return importText('zip_unsafe_path');
  const type = (entry.externalFileAttributes >>> 16) & 0o170000;
  if (entry.symlink || (type && type !== 0o100000 && type !== 0o040000))
    return importText('zip_link');
  if (entry.encrypted) return importText('zip_encrypted');
  if (entry.uncompressedSize > MAX_MEMBER) return importText('zip_member_size');
  if (entry.uncompressedSize > MAX_RATIO * entry.compressedSize) return importText('zip_ratio');
  if (/\.(zip|7z|tar|tgz|gz|rar|bz2|xz|jar)$/i.test(path)) return importText('zip_nested');
  return null;
}

async function expand(entry: FileEntry, budget: { remaining: number }): Promise<File> {
  const chunks: BlobPart[] = [];
  let size = 0;
  await entry.getData(
    new WritableStream<Uint8Array>({
      write(chunk) {
        size += chunk.byteLength;
        budget.remaining -= chunk.byteLength;
        if (budget.remaining < 0 || size > entry.uncompressedSize)
          throw new Error('Invalid expanded size');
        chunks.push(new Uint8Array(chunk));
      },
    }),
    { checkSignature: true, checkOverlappingEntry: true, useWebWorkers: false }
  );
  if (size !== entry.uncompressedSize) throw new Error('Invalid file size');
  const name = entry.filename.split('/').at(-1) ?? '';
  return new File(chunks, name);
}

export async function* archiveFiles(file: File): AsyncGenerator<ArchiveItem> {
  const path = file.name;
  if (file.size > MAX_MEMBER) {
    yield { path, error: importText('zip_size') };
    return;
  }
  const reader = new ZipReader(new BlobReader(file), {
    strictness: 'strict',
    filenameValidation: 'tolerant',
  });
  const budget = { remaining: MAX_TOTAL };
  try {
    const members: Entry[] = [];
    let total = 0;
    for await (const entry of reader.getEntriesGenerator()) {
      if (members.length >= MAX_ENTRIES) {
        yield { path, error: importText('zip_member_count') };
        return;
      }
      members.push(entry);
      if (!refusal(entry)) total += entry.uncompressedSize;
      if (total > MAX_TOTAL) {
        yield { path, error: importText('zip_expanded_size') };
        return;
      }
    }
    const names = new Set(members.map((entry) => entry.filename.split('/').at(-1)));
    if (
      names.has('ambr250 Experiment.txt') &&
      names.has('VariableIdentifiers.txt') &&
      members.every((entry) => !refusal(entry))
    ) {
      yield { path, file };
      return;
    }
    if (!members.some((entry) => !entry.directory)) yield { path, error: importText('zip_empty') };
    for (const entry of members) {
      const path = entry.filename;
      const error = refusal(entry);
      if (error) yield { path, error };
      else if (!entry.directory) {
        try {
          const child = await expand(entry, budget);
          const signature = new Uint8Array(await child.slice(0, 4).arrayBuffer());
          if (
            signature[0] === 80 &&
            signature[1] === 75 &&
            [3, 5, 7].includes(signature[2]) &&
            !/\.xlsx$/i.test(path)
          ) {
            yield { path, error: importText('zip_nested') };
          } else yield { path, file: child };
        } catch (error) {
          logError(error, { operation: 'extractEntry' });
          yield { path, error: importText('zip_member_damaged') };
        }
        if (budget.remaining < 0) return;
      }
    }
  } catch (error) {
    logError(error, { operation: 'openArchive' });
    yield { path, error: importText('zip_damaged') };
  } finally {
    await reader.close();
  }
}
