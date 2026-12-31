import { useCallback, useEffect, useRef } from 'react';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { type StagedSourceFileReceipt, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { fileIdentity, type ReviewFile } from '../lib/upload-destination';
import { plainUploadRefusal } from './use-plain-upload';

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
    if ('staged' in file) return;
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
    stagedId: 'staged' in file ? file.staged.id : (stage.receipt?.result.id ?? null),
    retry: stageFile,
  };
}
