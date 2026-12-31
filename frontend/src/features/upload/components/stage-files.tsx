import { Button } from '@/components/ui/button';
import { fileIdentity, type ReviewFile } from '@/features/upload/lib/upload-destination';
import type { FileStaging } from '../hooks/use-stage-files';

/** Stages every selected file, each as its own command, for a batch screen to ingest. */
export function StageFiles({
  files,
  automatic = false,
  staging: { stage, busy, outcomeOf },
}: {
  files: readonly ReviewFile[];
  automatic?: boolean;
  staging: FileStaging;
}) {
  const staged = files.filter((file) => outcomeOf(file) === null).length;
  const failed = files.filter((file) => typeof outcomeOf(file) === 'string');
  return (
    <div className="mt-4 space-y-2 text-center">
      {(!automatic || failed.length > 0) && (
        <Button
          type="button"
          variant="outline"
          disabled={busy || staged === files.length}
          onClick={() => void stage(files)}
        >
          {busy
            ? 'Staging…'
            : automatic
              ? `Retry ${failed.length} ${failed.length === 1 ? 'file' : 'files'}`
              : `Stage ${files.length} files`}
        </Button>
      )}
      <p role="status" className="text-sm">
        {staged > 0 && `${staged} of ${files.length} staged`}
      </p>
      {!automatic && failed.length > 0 && (
        <ul aria-label="Not staged" className="text-destructive text-left text-sm">
          {failed.map((file) => (
            <li key={fileIdentity(file)}>
              {file.name}: {outcomeOf(file)}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
