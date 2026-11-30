'use client';

import { useState } from 'react';
import type { ArtifactReceipt } from '@/lib/api/endpoints/artifacts';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { logError } from '@/lib/error-utils';
import type { ArtifactSpec, PreparationMode } from '@/lib/validation/artifacts.schema';
import { useArtifactCommand } from './use-artifact-command';

export interface SavedArtifact {
  artifactId: string;
  /** The background preparation request, or null when the artifact was prepared on save. */
  requestId: string | null;
}

export async function savedArtifact(
  result: ArtifactReceipt['result']
): Promise<SavedArtifact | null> {
  switch (result.kind) {
    case 'artifact':
      return { artifactId: result.id, requestId: null };
    case 'artifact_request': {
      const request = await artifactsAPI.request(result.id);
      return { artifactId: request.artifact_id, requestId: request.id };
    }
    default:
      return null;
  }
}

/**
 * Creates an artifact once. Any receipt means the artifact exists, so Save stays closed after
 * it even when the background request behind it cannot be read: a second Save would create a
 * second artifact.
 */
export function useArtifactSave() {
  const command = useArtifactCommand(null);
  const [resolving, setResolving] = useState(false);
  const [committed, setCommitted] = useState(false);
  const [linkFailed, setLinkFailed] = useState(false);

  const save = async (
    spec: ArtifactSpec,
    preparation: PreparationMode
  ): Promise<SavedArtifact | null> => {
    const receipt = await command.create(spec, preparation);
    if (!receipt) return null;
    setCommitted(true);
    setResolving(true);
    try {
      const saved = await savedArtifact(receipt.result);
      if (!saved) setLinkFailed(true);
      return saved;
    } catch (error) {
      logError(error);
      setLinkFailed(true);
      return null;
    } finally {
      setResolving(false);
    }
  };

  return {
    save,
    busy: command.busy || resolving,
    committed,
    linkFailed,
    error: command.error,
  };
}
