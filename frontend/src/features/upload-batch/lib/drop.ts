import type { ReviewFile } from '@/features/upload';
import { logError } from '@/lib/error-utils';
import { importText } from '@/lib/import-message';
import type { ArchiveItem } from './archive';

export type DropItem = ArchiveItem<ReviewFile> & { dropId?: number };

async function* walk(entry: FileSystemEntry): AsyncGenerator<ArchiveItem> {
  const path = entry.fullPath.slice(1);
  try {
    if (entry.isFile) {
      const file = await new Promise<File>((resolve, reject) =>
        (entry as FileSystemFileEntry).file(resolve, reject)
      );
      yield { path, file };
      return;
    }
    const reader = (entry as FileSystemDirectoryEntry).createReader();
    for (;;) {
      const page = await new Promise<FileSystemEntry[]>((resolve, reject) =>
        reader.readEntries(resolve, reject)
      );
      if (!page.length) return;
      for (const child of page) yield* walk(child);
    }
  } catch (error) {
    logError(error, { operation: 'openFolder' });
    yield { path, error: importText('drop_open_failed') };
  }
}

export async function* dropped(
  items: readonly (FileSystemEntry | File)[]
): AsyncGenerator<ArchiveItem> {
  for (const item of items) {
    const files =
      item instanceof File
        ? [{ file: item, path: item.webkitRelativePath || item.name }]
        : walk(item);
    for await (const row of files) {
      if ('file' in row && /\.zip$/i.test(row.file.name)) {
        const { archiveFiles } = await import('./archive');
        for await (const child of archiveFiles(row.file)) {
          yield {
            ...child,
            path:
              ('file' in child && child.file === row.file) ||
              ('error' in child && child.path === row.file.name)
                ? row.path
                : row.path + '/' + child.path,
          };
        }
      } else yield row;
    }
  }
}
