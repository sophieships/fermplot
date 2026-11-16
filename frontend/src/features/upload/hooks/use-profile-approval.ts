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
  const command = useReceiptCommand<SourceProfileReceipt>({
    invalidate: [['source-profiles', scopeKey]],
    refusal: uploadRefusal('approveSourceProfile'),
  });
  const [reading, setReading] = useState(false);
  const [readError, setReadError] = useState<string | null>(null);
  const created = useRef<{ profileId: string; body: string } | null>(null);
  const proposed = useRef(new Map<string, Proposed>());
  const approved = useRef<string | null>(null);
  const etags = useRef(new Map<string, string>());

  async function read<T>(operation: string, load: () => Promise<T>): Promise<T | null> {
    setReading(true);
    setReadError(null);
    try {
      return await load();
    } catch (failure) {
      logError(failure, { operation });
      setReadError(getApiErrorMessage(failure));
      return null;
    } finally {
      setReading(false);
    }
  }

  const firstRevision = (profileId: string) =>
    read('readSourceProfile', async (): Promise<Proposed> => {
      const { revisions } = await sourceProfilesAPI.get(profileId);
      return { profileId, revisionId: revisions[revisions.length - 1].id };
    });

  async function send(target: ProfileTarget, body: SourceProfileProposal) {
    const mine = created.current;
    const drafted = commandSignature('source_profiles.body', [body]);
    // A profile this review created takes the next revision: its name is taken for good.
    const into = 'name' in target && mine ? { profileId: mine.profileId } : target;
    if ('name' in into) {
      const receipt = await command.run(
        commandSignature('source_profiles.create', [into.name, body]),
        (key) => sourceProfilesAPI.create({ ...body, name: into.name }, key)
      );
      if (receipt === null) return null;
      created.current = { profileId: receipt.result.id, body: drafted };
      return firstRevision(receipt.result.id);
    }
    if (mine?.profileId === into.profileId && mine.body === drafted) {
      return firstRevision(into.profileId);
    }
    const receipt = await command.run(
      commandSignature('source_profiles.propose_revision', [into.profileId, body]),
      async (key) => {
        // If-Match is part of the command the key names, so a retried key resends the ETag
        // it was first sent with, even when its own commit has since moved the profile on.
        let etag = etags.current.get(key);
        if (etag === undefined) {
          etag = sourceProfileEtag(await sourceProfilesAPI.get(into.profileId));
          etags.current.set(key, etag);
        }
        return sourceProfilesAPI.propose(into.profileId, body, etag, key);
      }
    );
    return receipt && { profileId: into.profileId, revisionId: receipt.result.id };
  }

  async function propose(target: ProfileTarget, body: SourceProfileProposal) {
    const signature = commandSignature('source_profiles.propose', [target, body]);
    const known = proposed.current.get(signature);
    if (known) return known;
    const revision = await send(target, body);
    if (revision) proposed.current.set(signature, revision);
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

  const kindOf = async (match: SourceProfileMatch) =>
    read('readSourceProfileRevision', async () => {
      const { layout } = await sourceProfilesAPI.revision(
        match.profile.id,
        match.profile.revision.id
      );
      return fileKindOf(layout);
    });

  return {
    approve,
    kindOf,
    profileCreated: created.current !== null,
    busy: command.busy || reading,
    error: readError ?? command.error,
  };
}

export type ProfileApproval = ReturnType<typeof useProfileApproval>;
