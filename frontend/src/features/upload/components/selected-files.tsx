import { formatFileSize } from '@/lib/format-number';

export function SelectedFiles({
  files,
  locked,
  onRemove,
}: {
  files: File[];
  locked: boolean;
  onRemove: (name: string) => void;
}) {
  if (!files.length) return null;
  return (
    <div className="mt-6">
      <h3 className="text-lg font-medium text-foreground mb-2">Selected Files:</h3>
      <ul className="space-y-2">
        {files.map((file) => (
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
              onClick={() => onRemove(file.name)}
              disabled={locked}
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
