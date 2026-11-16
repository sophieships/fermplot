'use client';

import { useRef, useState } from 'react';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import {
  type SourceProfileProposal,
  sourceProfileEtag,
  sourceProfilesAPI,
} from '@/lib/api/endpoints/source-profiles';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import type { FileKind } from '@/lib/validation/file-upload.schema';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import type {
  SourceProfileMatch,
  SourceProfileReceipt,
} from '@/lib/validation/source-profiles.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { uploadRefusal } from './use-plain-upload';

type Proposed = { profileId: string; revisionId: string };

/** A new profile by the name it takes, or an existing one its next revision extends. */
export type ProfileTarget = { name: string } | { profileId: string };

export function fileKindOf(layout: LayoutFields): FileKind {
  return layout.target === 'samples' ? 'assay' : 'timeseries';
}

/**
 * Proposes a revision on a staged example file and approves it with the preview digest a
 * person saw. A step that committed is not sent again when a later one is retried.
 */
export function useProfileApproval(stagedId: string | null) {
  const { scopeKey } = useCurrentUser();
  const command = useReceiptCommand<Proposed | SourceProfileReceipt>({
    invalidate: [['source-profiles', scopeKey]],
    refusal: uploadRefusal('approveSourceProfile'),
  });
  const [reading, setReading] = useState(false);
  const [readError, setReadError] = useState<string | null>(null);
  const created = useRef<string | null>(null);
  const proposed = useRef<{ signature: string; revision: Proposed } | null>(null);
  const approved = useRef<string | null>(null);

  async function propose(target: ProfileTarget, body: SourceProfileProposal) {
    // A profile this review created takes the next revision: its name is taken for good.
    const into = 'name' in target && created.current !== null ? { profileId: created.current } : target;
    const signature = commandSignature('source_profiles.propose', [into, body]);
    if (proposed.current?.signature === signature) return proposed.current.revision;
    const revision = await command.run(signature, async (key): Promise<Proposed> => {
      if ('name' in into) {
        const receipt = await sourceProfilesAPI.create({ ...body, name: into.name }, key);
        created.current = receipt.result.id;
        const profile = await sourceProfilesAPI.get(receipt.result.id);
        return { profileId: profile.id, revisionId: profile.revisions[0].id };
      }
      const profile = await sourceProfilesAPI.get(into.profileId);
      const etag = sourceProfileEtag(profile);
      const receipt = await sourceProfilesAPI.propose(into.profileId, body, etag, key);
      return { profileId: into.profileId, revisionId: receipt.result.id };
    });
    if (revision !== null) proposed.current = { signature, revision };
    return revision;
  }

  async function approve(
    target: ProfileTarget,
    proposal: Omit<SourceProfileProposal, 'source_file_id'>,
    previewDigest: string
  ): Promise<string | null> {
    if (stagedId === null) return null;
    setReadError(null);
    const revision = await propose(target, { ...proposal, source_file_id: stagedId });
    if (revision === null) return null;
    if (approved.current !== revision.revisionId) {
      const body = { preview_digest: previewDigest, source_file_id: stagedId };
      const receipt = await command.run(
        commandSignature('source_profiles.approve_revision', [revision.revisionId, body]),
        (key) => sourceProfilesAPI.approve(revision.profileId, revision.revisionId, body, key)
      );
      if (receipt === null) return null;
      approved.current = revision.revisionId;
    }
    return revision.revisionId;
  }

  async function kindOf(match: SourceProfileMatch): Promise<FileKind | null> {
    setReading(true);
    setReadError(null);
    try {
      const revision = await sourceProfilesAPI.revision(match.profile.id, match.profile.revision.id);
      return fileKindOf(revision.layout);
    } catch (failure) {
      logError(failure, { operation: 'readSourceProfileRevision' });
      setReadError(getApiErrorMessage(failure));
      return null;
    } finally {
      setReading(false);
    }
  }

  return {
    approve,
    kindOf,
    busy: command.busy || reading,
    error: readError ?? command.error,
  };
}

export type ProfileApproval = ReturnType<typeof useProfileApproval>;
