import { Link } from '@tanstack/react-router';
import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { fileIdentity, StageFiles, useStageFiles } from '@/features/upload';
import { logError } from '@/lib/error-utils';
import type { DropItem } from '../lib/drop';
import { fileProblem, type Reading, readDrop, readingLabel } from '../lib/drop-reading';

export function ExperimentDrop({
  items,
  remove,
}: {
  items: DropItem[];
  remove: (item: DropItem) => void;
}) {
  const [readings, setReadings] = useState(new Map<File, Reading>());
  const seen = useRef(new Set<string>());
  const staging = useStageFiles(async (file, id) => {
    let read: Reading;
    try {
      read = await readDrop(file, id, seen.current);
    } catch (error) {
      logError(error, { operation: 'inspectDrop' });
      read = { id, digest: '', error: fileProblem(error) };
    }
    setReadings((current) => new Map(current).set(file, read));
  });
  const files = items.flatMap((row) => ('file' in row ? [row.file] : []));
  const started = useRef(new Set<File>());
  useEffect(() => {
    if (staging.busy) return;
    const pending = files.filter((file) => !started.current.has(file));
    if (!pending.length) return;
    for (const file of pending) started.current.add(file);
    void staging.stage(pending);
  }, [files, staging]);
  return (
    <section className="mt-6 space-y-3">
      <h3 className="text-lg font-medium">Files to import</h3>
      <ul className="divide-y">
        {items.map((item, index) => {
          const file = 'file' in item ? item.file : null;
          const read = file ? readings.get(file) : null;
          const problem =
            'error' in item ? item.error : (staging.outcomeOf(item.file) ?? read?.error);
          return (
            <li
              className="flex items-start justify-between gap-2 py-3 text-sm"
              key={file ? fileIdentity(file) : item.path + index}
            >
              <div className="min-w-0 space-y-1 [overflow-wrap:anywhere]">
                <strong>{item.path}</strong>
                {read && !read.duplicate && <div>{readingLabel(read)}</div>}
                {problem ? (
                  <p className="text-destructive">Not readable · {problem}</p>
                ) : read?.duplicate ? (
                  <Link className="underline" to="/runs/$id" params={{ id: read.duplicate }}>
                    Already imported · View run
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
                onClick={() => remove(item)}
              >
                Remove
              </Button>
            </li>
          );
        })}
      </ul>
      {files.length > 0 && <StageFiles files={files} staging={staging} />}
    </section>
  );
}
