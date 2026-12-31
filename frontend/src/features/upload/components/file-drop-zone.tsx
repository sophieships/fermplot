import { type DragEvent, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { type DropItem, dropped } from '@/features/upload-batch';

export const FILE_BROWSE_INPUT_ID = 'file-browse-input';

export function isSystemFile(path: string) {
  return /(?:^|\/)(?:__MACOSX(?:\/|$)|\.DS_Store$|Thumbs\.db$|~\$)/i.test(path);
}

export function FileDropZone({
  readOnlyReason,
  onFiles,
  onBatch,
}: {
  readOnlyReason: string | null;
  onFiles: (files: File[]) => void;
  onBatch: (items: DropItem[]) => void;
}) {
  const [dragging, setDragging] = useState(false);
  const [reading, setReading] = useState(false);
  const allowed = readOnlyReason === null && !reading;
  const permission = useRef(allowed);
  permission.current = readOnlyReason === null;
  const colors = dragging
    ? 'border-primary bg-primary/10'
    : 'border-muted-foreground/30 hover:border-muted-foreground/50 bg-background';

  function drag(event: DragEvent, over: boolean) {
    event.preventDefault();
    event.stopPropagation();
    setDragging(allowed && over);
  }

  async function select(items: (FileSystemEntry | File)[]) {
    if (!allowed || !items.length) return;
    setReading(true);
    try {
      const rows: DropItem[] = [];
      for await (const row of dropped(items)) {
        if (!permission.current) return;
        rows.push(row);
      }
      const [only] = rows;
      if (
        rows.length === 1 &&
        'file' in only &&
        only.path === only.file.name &&
        !isSystemFile(only.path)
      )
        onFiles([only.file]);
      else onBatch(rows.length ? rows : [{ path: 'Folder', error: 'No files found.' }]);
    } finally {
      setReading(false);
    }
  }

  return (
    <div
      onDragOver={(event) => drag(event, true)}
      onDragLeave={(event) => drag(event, false)}
      onDrop={(event) => {
        drag(event, false);
        const entries = Array.from(event.dataTransfer.items ?? []).flatMap<FileSystemEntry | File>(
          (item) => {
            const entry = item.webkitGetAsEntry?.() ?? item.getAsFile();
            return entry ? [entry] : [];
          }
        );
        void select(entries.length ? entries : Array.from(event.dataTransfer.files));
      }}
      className={`rounded-md border-2 border-dashed p-8 text-center transition-colors duration-200 ease-in-out focus-within:ring-2 focus-within:ring-ring ${colors}`}
    >
      <input
        type="file"
        multiple
        onChange={(event) => {
          void select(Array.from(event.target.files ?? []));
          event.target.value = '';
        }}
        disabled={!allowed}
        className="sr-only"
        id={FILE_BROWSE_INPUT_ID}
      />
      {readOnlyReason === null ? (
        <>
          <p className="text-muted-foreground">
            {reading
              ? 'Reading files…'
              : dragging
                ? 'Release to drop files'
                : 'Drop files, a folder or a ZIP here'}
          </p>
          <div className="mt-3 flex flex-wrap justify-center gap-2">
            <Button asChild>
              <label className="cursor-pointer" htmlFor={FILE_BROWSE_INPUT_ID}>
                Browse for files
              </label>
            </Button>
            <input
              id="browse-folder"
              type="file"
              webkitdirectory=""
              multiple
              disabled={!allowed}
              className="sr-only"
              onChange={(event) => {
                void select(Array.from(event.target.files ?? []));
                event.target.value = '';
              }}
            />
            <Button asChild variant="outline">
              <label className="cursor-pointer" htmlFor="browse-folder">
                Browse for folder
              </label>
            </Button>
          </div>
        </>
      ) : (
        <>
          <Button type="button" disabled>
            Browse for files
          </Button>
          <p className="text-muted-foreground mt-3 text-sm">{readOnlyReason}</p>
        </>
      )}
    </div>
  );
}
