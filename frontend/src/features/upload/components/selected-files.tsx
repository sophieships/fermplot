import { Button } from '@/components/ui/button';
import { formatFileSize } from '@/lib/format-number';
import type { ReviewFile } from '../hooks/use-staged-file';

export function SelectedFiles({
  selectedFiles,
  destinationLocked,
  removeFile,
}: {
  selectedFiles: File[];
  destinationLocked: boolean;
  removeFile: (name: string) => void;
}) {
  return (
    <div className="mt-6">
      <h3 className="text-lg font-medium text-foreground mb-2">Selected Files:</h3>
      <ul className="space-y-2">
        {selectedFiles.map((file) => (
          <li
            key={`${file.name}-${file.size}-${file.lastModified}`}
            className="flex justify-between items-center p-3 bg-muted rounded-md shadow-sm"
          >
            <div>
              <p className="text-sm font-medium text-foreground">{file.name}</p>
              <p className="text-xs text-muted-foreground">
                {formatFileSize(file.size)} - {file.type}
              </p>
            </div>
            <button
              type="button"
              onClick={() => removeFile(file.name)}
              disabled={destinationLocked}
              className="text-destructive hover:text-destructive/80 font-semibold text-sm transition-colors disabled:opacity-50"
              aria-label={`Remove ${file.name}`}
            >
              Remove
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function SelectedArrival({
  file,
  busy,
  onBack,
}: {
  file: Exclude<ReviewFile, File>;
  busy: boolean;
  onBack: () => void;
}) {
  return (
    <div className="flex items-center justify-between gap-2">
      <h3 className="font-medium [overflow-wrap:anywhere]">
        {file.inbox.folder} / {file.name} · Version {file.inbox.version}
      </h3>
      <Button type="button" variant="ghost" disabled={busy} onClick={onBack}>
        Back to upload
      </Button>
    </div>
  );
}

export function SkippedFiles({ skipped }: { skipped: { path: string }[] }) {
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
