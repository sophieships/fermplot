import { type DragEvent, useState } from 'react';
import { Button } from '@/components/ui/button';

export const FILE_BROWSE_INPUT_ID = 'file-browse-input';

export function FileDropZone({
  readOnlyReason,
  onFiles,
}: {
  readOnlyReason: string | null;
  onFiles: (files: File[]) => void;
}) {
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
        multiple
        onChange={(event) => select(event.target.files)}
        disabled={!allowed}
        className="sr-only"
        id={FILE_BROWSE_INPUT_ID}
      />
      {allowed ? (
        <>
          <p className="text-muted-foreground">
            {dragging ? 'Release to drop files' : 'Drag and drop a file here'}
          </p>
          <Button asChild className="mt-3 cursor-pointer">
            <label htmlFor={FILE_BROWSE_INPUT_ID}>Browse for files</label>
          </Button>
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
