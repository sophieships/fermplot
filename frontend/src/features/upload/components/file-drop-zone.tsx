import { type DragEvent, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';

export function FileDropZone({
  multiple,
  readOnlyReason,
  onFiles,
}: {
  multiple: boolean;
  readOnlyReason: string | null;
  onFiles: (files: File[]) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const allowed = readOnlyReason === null;
  const colors = dragging
    ? 'border-primary bg-primary/10'
    : 'border-muted-foreground/30 hover:border-muted-foreground/50 bg-background';

  function drag(event: DragEvent, over: boolean) {
    event.preventDefault();
    event.stopPropagation();
    setDragging(allowed && over);
  }

  function select(files: FileList | null) {
    if (allowed && files) onFiles(Array.from(files));
  }

  return (
    <div
      role="group"
      aria-label="File upload"
      onDragOver={(event) => drag(event, true)}
      onDragLeave={(event) => drag(event, false)}
      onDrop={(event) => {
        drag(event, false);
        select(event.dataTransfer.files);
      }}
      className={`rounded-md border-2 border-dashed p-8 text-center transition-colors duration-200 ease-in-out focus-within:ring-2 focus-within:ring-ring ${colors}`}
    >
      <input
        type="file"
        multiple={multiple}
        onChange={(event) => select(event.target.files)}
        disabled={!allowed}
        hidden
        ref={input}
        aria-label="Browse for files"
        id="file-browse-input"
      />
      {allowed && (
        <p className="text-muted-foreground">
          {dragging ? 'Release to drop files' : 'Drag and drop a file here'}
        </p>
      )}
      <Button
        type="button"
        variant="cta"
        className="mt-3"
        disabled={!allowed}
        onClick={() => input.current?.click()}
      >
        Browse for files
      </Button>
      {!allowed && <p className="text-muted-foreground mt-3 text-sm">{readOnlyReason}</p>}
    </div>
  );
}
