import { useEffect, useRef, useState } from 'react';
import { plainUploadRefusal } from '@/features/upload/hooks/use-plain-upload';
import { fileIdentity, type ReviewFile } from '@/features/upload/lib/upload-destination';
import { sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { newIdempotencyKey } from '@/lib/api/idempotency';

const STAGE_RETRY = { times: 4, delay: 5000 };
const UNCONFIRMED = 'The result could not be confirmed. Stage again to recover it.';

/**
 * Stages each file as its own command, one after another. A file whose result is uncertain
 * keeps its key, so staging it again replays the first attempt. Leaving the page, or its
 * workspace, stops the files not yet sent.
 */
export function useStageFiles(afterStage?: (file: ReviewFile, id: string) => Promise<void>) {
  const keys = useRef(new Map<number, string>());
  const staged = useRef(new Set<number>());
  const [failures, setFailure] = useState<ReadonlyMap<number, string | null>>(new Map());
  const [busy, setBusy] = useState(false);
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);

  async function stage(files: readonly ReviewFile[]) {
    setBusy(true);
    for (const file of files) {
      if (!live.current) return;
      const id = fileIdentity(file);
      if (staged.current.has(id)) continue;
      const key = keys.current.get(id) ?? newIdempotencyKey();
      keys.current.set(id, key);
      try {
        const stagedId =
          'staged' in file
            ? file.staged.id
            : (await sourceFilesAPI.stage(file, key, { retry: STAGE_RETRY })).result.id;
        if (live.current) await afterStage?.(file, stagedId);
        staged.current.add(id);
        setFailure((current) => new Map(current).set(id, null));
      } catch (error) {
        const refused = plainUploadRefusal(error);
        if (refused && !refused.retain) keys.current.delete(id);
        setFailure((current) => new Map(current).set(id, refused?.error ?? UNCONFIRMED));
      }
    }
    setBusy(false);
  }

  /** Undefined until the file is sent, null once it is staged, else why it was not. */
  const outcomeOf = (file: ReviewFile) => failures.get(fileIdentity(file));
  function restage(file: ReviewFile) {
    const id = fileIdentity(file);
    if (staged.current.delete(id)) keys.current.delete(id);
    return stage([file]);
  }
  return { stage, restage, busy, outcomeOf };
}

export type FileStaging = ReturnType<typeof useStageFiles>;
