import { Link } from '@tanstack/react-router';
import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { fileIdentity, StageFiles } from '@/features/upload';
import { logError } from '@/lib/error-utils';
import { importText } from '@/lib/import-message';
import { useDropStage } from '../hooks/use-drop-stage';
import type { DropItem } from '../lib/drop';
import {
  duplicateFiles,
  fileProblem,
  type Reading,
  readDrop,
  readingLabel,
} from '../lib/drop-reading';

export function ExperimentDrop({
  items,
  remove,
}: {
  items: DropItem[];
  remove: (item: DropItem) => void;
}) {
  const [readings, setReadings] = useState(new Map<File, Reading>());
  const staging = useDropStage(async (file, id) => {
    let read: Reading;
    try {
      read = await readDrop(file, id);
    } catch (error) {
      logError(error, { operation: 'inspectDrop' });
      read = { id, digest: '', error: fileProblem(error) };
    }
    setReadings((current) => new Map(current).set(file, read));
  });
  const files = items.flatMap((row) => ('file' in row ? [row.file] : []));
  const duplicates = duplicateFiles(files, readings);
  const started = useRef(new Set<File>());
  useEffect(() => {
    if (staging.busy) return;
    const pending = files.filter((file) => !started.current.has(file));
    if (!pending.length) return;
    for (const file of pending) started.current.add(file);
    void staging.stage(pending);
  }, [files, staging]);
  async function discard(item: DropItem, file: File | null) {
    if (file && !(await staging.discard(file))) return;
    remove(item);
  }
  return (
    <section className="mt-6 space-y-3">
      <h3 className="text-lg font-medium">Files to import</h3>
      <ul className="divide-y">
        {items.map((item, index) => {
          const file = 'file' in item ? item.file : null;
          const read = file ? readings.get(file) : null;
          const original = file && duplicates.get(file);
          const duplicateOf =
            original && items.find((entry) => 'file' in entry && entry.file === original)?.path;
          const problem =
            'error' in item ? item.error : (staging.outcomeOf(item.file) ?? read?.error);
          return (
            <li
              className="flex items-start justify-between gap-2 py-3 text-sm"
              key={file ? fileIdentity(file) : item.path + index}
            >
              <div className="min-w-0 space-y-1 [overflow-wrap:anywhere]">
                <strong>{item.path}</strong>
                {file && staging.failure === file && (
                  <p role="alert">{importText('drop_remove_failed')}</p>
                )}
                {read && !read.duplicate && <div>{readingLabel(read)}</div>}
                {duplicateOf ? (
                  <p>Duplicate of {duplicateOf}</p>
                ) : problem ? (
                  <p className="text-destructive">Not readable · {problem}</p>
                ) : read?.duplicate ? (
                  <Link className="underline" to="/runs/$id" params={{ id: read.duplicate }}>
                    Duplicate of {read.duplicateName} ·{' '}
                    {read.processing ? 'Import in progress' : 'Already imported'} · View run
                  </Link>
                ) : !read ? (
                  'Reading…'
                ) : read.kind === 'timeseries' || read.kind === 'assay' ? (
                  'Ready'
                ) : (
                  'Needs review'
                )}
              </div>
              <Button
                variant="ghost"
                size="sm"
                aria-label={'Remove ' + item.path}
                disabled={staging.busy}
                onClick={() => void discard(item, file)}
              >
                Remove
              </Button>
            </li>
          );
        })}
      </ul>
      {files.length > 0 && <StageFiles files={files} staging={staging} automatic />}
    </section>
  );
}
