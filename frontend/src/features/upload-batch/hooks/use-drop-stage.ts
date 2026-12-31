import { useRef, useState } from 'react';
import { type ReviewFile, useStageFiles } from '@/features/upload';
import { sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { isAPIError } from '@/lib/api/errors';
import { newIdempotencyKey } from '@/lib/api/idempotency';
import { logError } from '@/lib/error-utils';
import { signedInStorageKey, writeStoredJson } from '@/lib/storage';
import { useCurrentUser } from '@/providers/auth-provider';

export function useDropStage(afterStage: (file: ReviewFile, id: string) => Promise<void>) {
  const { scopeKey } = useCurrentUser();
  const ids = useRef(new Map<File, string>());
  const [removing, setRemoving] = useState(false);
  const [failure, setFailure] = useState<ReviewFile | null>(null);
  function remember() {
    writeStoredJson(signedInStorageKey(scopeKey, 'last-drop'), [...ids.current.values()]);
  }
  const staging = useStageFiles(async (file, id) => {
    if (!('staged' in file)) {
      ids.current.set(file, id);
      remember();
    }
    await afterStage(file, id);
  });
  async function discard(file: ReviewFile) {
    const id = 'staged' in file ? file.staged.id : ids.current.get(file);
    if (!id) return true;
    setRemoving(true);
    setFailure(null);
    try {
      await sourceFilesAPI.remove(id, newIdempotencyKey());
    } catch (error) {
      if (!isAPIError(error) || error.status !== 404) {
        logError(error, { operation: 'removeStagedFile' });
        setFailure(file);
        return false;
      }
    } finally {
      setRemoving(false);
    }
    if (!('staged' in file)) {
      ids.current.delete(file);
      remember();
    }
    return true;
  }
  return { ...staging, busy: staging.busy || removing, discard, failure };
}
