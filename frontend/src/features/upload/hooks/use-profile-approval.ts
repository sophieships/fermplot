import { useRef, useState } from 'react';
import { z } from 'zod';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import {
  type SourceProfileProposal,
  type SourceProfileReceipt,
  sourceProfileEtag,
  sourceProfilesAPI,
} from '@/lib/api/endpoints/source-profiles';
import type { FileKind } from '@/lib/api/endpoints/upload';
import { isAPIError } from '@/lib/api/errors';
import { problemDetail } from '@/lib/api/problem';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { uploadRefusal } from './use-plain-upload';

type Proposed = { profileId: string; revisionId: string };

/** A new profile by the name it takes, or an existing one its next revision extends. */
export type ProfileTarget = { name: string } | { profileId: string };

export function fileKindOf(layout: LayoutFields): FileKind {
  return layout.target === 'samples' ? 'assay' : 'timeseries';
}

type Approval = Parameters<typeof sourceProfilesAPI.approve>[2];

export function useProfileDecision() {
  const { scopeKey } = useCurrentUser();
  const command = useReceiptCommand<SourceProfileReceipt>({
    invalidate: [
      ['source-profiles', scopeKey],
      ['source-profile-revision', scopeKey],
    ],
    refusal: uploadRefusal('decideSourceProfile', {
      not_found: 'Check profile history or restage the original example.',
      preview_digest_mismatch: 'The preview changed. Preview the example again before approving.',
    }),
  });

  function decide({ profileId, revisionId }: Proposed, approval: Approval | null) {
    const operation = approval
      ? 'source_profiles.approve_revision'
      : 'source_profiles.reject_revision';
    return command.run(commandSignature(operation, [profileId, revisionId, approval]), (key) =>
      approval
        ? sourceProfilesAPI.approve(profileId, revisionId, approval, key)
        : sourceProfilesAPI.reject(profileId, revisionId, key)
    );
  }

  return { ...command, decide };
}

/**
 * Proposes a revision on a staged example file and approves it with the preview digest a
 * person saw. A step that committed is not sent again when a later one is retried.
 */
export function useProfileApproval(stagedId: string | null, suggestName?: (name: string) => void) {
  const { scopeKey } = useCurrentUser();
  const command = useReceiptCommand<SourceProfileReceipt>({
    invalidate: [['source-profiles', scopeKey]],
    refusal: (failure) => {
      const conflict =
        isAPIError(failure) &&
        problemDetail(
          failure.body,
          z.object({
            code: z.literal('source_profile_name_taken'),
            suggested_name: z.string(),
          })
        );
      if (conflict && suggestName) {
        suggestName(conflict.suggested_name);
        return { error: 'That name was taken. Check the suggested name and approve again.' };
      }
      return uploadRefusal('approveSourceProfile')(failure);
    },
  });
  const decision = useProfileDecision();
  const [reading, setReading] = useState(false);
  const [readError, setReadError] = useState<string | null>(null);
  const created = useRef<{ profileId: string; body: string } | null>(null);
  const proposed = useRef(new Map<string, Proposed>());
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
    if (decision.receipt?.result.id !== revision.revisionId) {
      const receipt = await decision.decide(revision, {
        preview_digest: previewDigest,
        source_file_id: stagedId,
      });
      if (receipt === null) return null;
    }
    return revision.revisionId;
  }

  return {
    approve,
    profileCreated: created.current !== null,
    busy: command.busy || decision.busy || reading,
    error: readError ?? command.error ?? decision.error,
  };
}

export type ProfileApproval = ReturnType<typeof useProfileApproval>;
