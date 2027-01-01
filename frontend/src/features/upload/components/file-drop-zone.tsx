import { type DragEvent, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { type DropItem, dropped, preloadExperimentDrop } from '@/features/upload-batch';
import { importText } from '@/lib/import-message';

export function isSystemFile(path: string) {
  return /(?:^|\/)(?:__MACOSX(?:\/|$)|\.DS_Store$|Thumbs\.db$|~\$)/i.test(path);
}

export function SkippedFiles({ skipped }: { skipped: DropItem[] }) {
  if (!skipped.length) return null;
  return (
    <details className="mt-3 text-sm">
      <summary>Skipped system files ({skipped.length})</summary>
      <ul>
        {skipped.map((item, index) => (
          <li key={item.path + index}>{item.path}</li>
        ))}
      </ul>
    </details>
  );
}

export function FileDropZone({
  multiple,
  readOnlyReason,
  onFiles,
  onBatch,
}: {
  multiple: boolean;
  readOnlyReason: string | null;
  onFiles: (files: File[]) => void;
  onBatch: (items: DropItem[]) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const folder = useRef<HTMLInputElement>(null);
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
        only.file instanceof File &&
        only.path === only.file.name &&
        !isSystemFile(only.path)
      )
        onFiles([only.file]);
      else onBatch(rows.length ? rows : [{ path: 'Folder', error: importText('drop_empty') }]);
    } finally {
      setReading(false);
    }
  }

  return (
    <div
      role="group"
      aria-label="File upload"
      onDragEnter={multiple && allowed ? preloadExperimentDrop : undefined}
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
        multiple={multiple}
        onClick={multiple ? preloadExperimentDrop : undefined}
        onChange={(event) => {
          void select(Array.from(event.target.files ?? []));
          event.target.value = '';
        }}
        disabled={!allowed}
        hidden
        ref={input}
        aria-label="Browse for files"
        id="file-browse-input"
      />
      {readOnlyReason === null && (
        <p className="text-muted-foreground">
          {reading
            ? 'Reading files…'
            : dragging
              ? 'Release to drop files'
              : multiple
                ? 'Drop files, a folder or a ZIP here'
                : 'Drag and drop a file here'}
        </p>
      )}
      <div className="mt-3 flex flex-wrap justify-center gap-2">
        <Button
          type="button"
          variant="cta"
          disabled={!allowed}
          onClick={() => input.current?.click()}
        >
          Browse for files
        </Button>
        {multiple && (
          <>
            <input
              ref={folder}
              hidden
              aria-label="Browse for folder"
              type="file"
              webkitdirectory=""
              onClick={preloadExperimentDrop}
              multiple
              disabled={!allowed}
              onChange={(event) => {
                void select(Array.from(event.target.files ?? []));
                event.target.value = '';
              }}
            />
            <Button
              type="button"
              variant="outline"
              disabled={!allowed}
              onClick={() => folder.current?.click()}
            >
              Browse for folder
            </Button>
          </>
        )}
      </div>
      {readOnlyReason && <p className="text-muted-foreground mt-3 text-sm">{readOnlyReason}</p>}
    </div>
  );
}
