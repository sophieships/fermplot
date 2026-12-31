import { Link } from '@tanstack/react-router';
import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { fileIdentity, StageFiles } from '@/features/upload';
import { logError } from '@/lib/error-utils';
import { useDropStage } from '../hooks/use-drop-stage';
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
  const staging = useDropStage(async (file, id) => {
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
  async function discard(item: DropItem, file: File | null, read?: Reading | null) {
    if (file && !(await staging.discard(file))) return;
    if (read && !read.error) seen.current.delete(read.digest);
    remove(item);
  }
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
            <FileResult
              key={file ? fileIdentity(file) : item.path + index}
              path={item.path}
              read={read}
              problem={problem}
              detail={
                file &&
                staging.failure === file && (
                  <p role="alert">Could not remove the staged file. Try again.</p>
                )
              }
            >
              <Button
                variant="ghost"
                size="sm"
                aria-label={'Remove ' + item.path}
                disabled={staging.busy}
                onClick={() => void discard(item, file, read)}
              >
                Remove
              </Button>
            </FileResult>
          );
        })}
      </ul>
      {files.length > 0 && <StageFiles files={files} staging={staging} />}
    </section>
  );
}

export function FileResult({
  path,
  read,
  problem,
  detail,
  children,
}: {
  path: string;
  read?: Reading | null;
  problem?: string | null;
  detail?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <li className="flex items-start justify-between gap-2 py-3 text-sm">
      <div className="min-w-0 space-y-1 [overflow-wrap:anywhere]">
        <strong>{path}</strong>
        {read && !read.duplicate && <div>{read.layout ?? readingLabel(read)}</div>}
        {detail}
        {problem ? (
          <p className="text-destructive">Not readable · {problem}</p>
        ) : read?.duplicate ? (
          <Link className="underline" to="/runs/$id" params={{ id: read.duplicate }}>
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
      {children}
    </li>
  );
}
