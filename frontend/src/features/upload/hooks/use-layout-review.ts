'use client';

import { keepPreviousData, skipToken, useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import type { StagedSourceFileReceipt } from '@/lib/validation/source-files.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { type LayoutAnswers, draftLayout } from '../lib/layout-answers';
import { fileIdentity } from '../lib/upload-destination';
import { plainUploadRefusal } from './use-plain-upload';

/** Stages one file, drafts its layout from the answers given, and previews each complete draft. */
export function useLayoutReview(file: File, timezone: string) {
  const { scopeKey } = useCurrentUser();
  const stage = useReceiptCommand<StagedSourceFileReceipt>({
    invalidate: [],
    refusal: plainUploadRefusal,
  });
  const stagedId = stage.receipt?.result.id ?? null;
  const [answers, setAnswers] = useState<LayoutAnswers>({});

  const inspection = useQuery({
    queryKey: ['source-file-inspection', scopeKey, stagedId],
    queryFn:
      stagedId === null ? skipToken : ({ signal }) => sourceFilesAPI.inspect(stagedId, { signal }),
    staleTime: Number.POSITIVE_INFINITY,
  });
  const proposal = inspection.data?.proposal ?? null;
  const draft = proposal ? draftLayout(proposal, answers) : null;
  const profile = draft?.profile ?? null;
  const zone = timezone || null;

  const preview = useQuery({
    queryKey: ['source-file-preview', scopeKey, stagedId, profile, zone],
    queryFn:
      stagedId === null || profile === null
        ? skipToken
        : async ({ signal }) => ({
            profile,
            preview: await sourceFilesAPI.preview(
              stagedId,
              { layout_profile: profile, timezone: zone },
              { signal }
            ),
          }),
    placeholderData: keepPreviousData,
    retry: false,
  });

  return {
    stage: () =>
      stage.run(commandSignature('source_files.stage', [fileIdentity(file)]), (key) =>
        sourceFilesAPI.stage(file, key)
      ),
    staging: stage.busy,
    stageError: stage.error,
    stagedId,
    inspection,
    proposal,
    draft,
    answers,
    answer: (key: string, optionId: string) =>
      setAnswers((current) => ({ ...current, [key]: optionId })),
    preview,
  };
}
