'use client';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useRef } from 'react';
import { apiTokensAPI } from '@/lib/api/endpoints/api-tokens';
import { isAPIError, isValidationError } from '@/lib/api/errors';
import { SHARED_REFUSALS } from '@/lib/api/problem';
import { newIdempotencyKey } from '@/lib/api/idempotency';
import type {
  DelegatedCredentialCreate,
  DelegatedCredentialCreated,
} from '@/lib/validation/delegated-credentials.schema';
import { useCurrentUser } from '@/providers/auth-provider';

export const AGENT_CREDENTIALS_KEY = 'agent-credentials';
export const MANAGEMENT_ROLE_REQUIRED =
  'Only a scientist or admin of this workspace can mint, list or revoke agent credentials (workspace_permission_denied).';

const CREATE_MESSAGES: Record<string, string> = {
  ...SHARED_REFUSALS,
  delegated_credential_limit_reached:
    'This workspace already holds the maximum of 20 active credentials for you. Revoke one first.',
  human_session_required: 'Only a signed-in person can mint, list or revoke a credential.',
  workspace_permission_denied: MANAGEMENT_ROLE_REQUIRED,
  delegated_access_unavailable:
    'Agent credentials are unavailable: this server runs without the workspace boundary that would govern them (delegated_access_unavailable).',
};

export function credentialError(error: unknown, fallback: string): string {
  if (isValidationError(error)) {
    return 'The server’s answer could not be read. Check the credential list before retrying.';
  }
  if (!isAPIError(error)) return fallback;
  if (error.status === 429) return 'Too many requests. Wait before trying again.';
  const detail = (error.body as { detail?: { code?: string } } | undefined)?.detail;
  return (detail?.code && CREATE_MESSAGES[detail.code]) || fallback;
}

export function useAgentCredentials(enabled: boolean) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: [AGENT_CREDENTIALS_KEY, scopeKey],
    queryFn: ({ signal }) => apiTokensAPI.list({ signal }),
    enabled,
    staleTime: 0,
    gcTime: 0,
    retry: false,
  });
}

/**
 * One idempotency key per attempt at the same request: a retry after a lost response replays
 * the receipt and answers `secret_available: false` instead of minting a second credential.
 */
export function useCredentialCommands() {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const key = useRef<string | null>(null);
  const invalidate = () => client.invalidateQueries({ queryKey: [AGENT_CREDENTIALS_KEY, scopeKey] });

  const create = useMutation<DelegatedCredentialCreated, unknown, DelegatedCredentialCreate>({
    mutationFn: (body) => {
      key.current ??= newIdempotencyKey();
      return apiTokensAPI.create(body, key.current);
    },
    // The result carries the secret. Once the view resets the mutation the entry is
    // collected at once rather than sitting in the mutation cache for the default five minutes.
    gcTime: 0,
    onSuccess: () => {
      key.current = null;
      void invalidate();
    },
  });

  const revoke = useMutation({
    mutationFn: (credentialId: string) => apiTokensAPI.revoke(credentialId),
    onSettled: () => void invalidate(),
  });

  return { create, revoke, forgetIdempotencyKey: () => (key.current = null) };
}
