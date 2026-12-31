import { useCallback, useEffect, useRef } from 'react';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import {
  type StagedSourceFile,
  type StagedSourceFileReceipt,
  sourceFilesAPI,
} from '@/lib/api/endpoints/source-files';
import { fileIdentity } from '../lib/upload-destination';
import { plainUploadRefusal } from './use-plain-upload';

export type ReviewFile =
  | File
  | { name: string; stagedId: string; inbox: NonNullable<StagedSourceFile['inbox']> };

/** Mount once per workspace and file so review edits retain the same staged bytes. */
export function useStagedFile(file: ReviewFile, enabled = true) {
  const stage = useReceiptCommand<StagedSourceFileReceipt>({
    invalidate: [],
    refusal: plainUploadRefusal,
    independentAttempts: true,
  });
  const started = useRef(false);
  const { run } = stage;
  const stageFile = useCallback(() => {
    if ('stagedId' in file) return;
    void run(commandSignature('source_files.stage', [fileIdentity(file)]), (key) =>
      sourceFilesAPI.stage(file, key)
    );
  }, [file, run]);

  useEffect(() => {
    if (!enabled || started.current) return;
    started.current = true;
    stageFile();
  }, [enabled, stageFile]);

  return {
    ...stage,
    stagedId: 'stagedId' in file ? file.stagedId : (stage.receipt?.result.id ?? null),
    retry: stageFile,
  };
}
