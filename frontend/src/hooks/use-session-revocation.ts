'use client';

import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useState } from 'react';
import { z } from 'zod';
import { isAPIError } from '@/lib/api/errors';
import { problemDetail } from '@/lib/api/problem';

const RefusalDetailSchema = z.union([z.string(), z.object({ code: z.string() })]);
const SESSION_CODES = new Set([
  'credential_revoked',
  'Invalid session token',
  'Missing session token',
  'Principal deactivated',
]);

export type Revocation = 'session' | 'workspace';

export function useSessionRevocation(): { revoked: Revocation | null; settle: () => void } {
  const client = useQueryClient();
  const [revoked, setRevoked] = useState<Revocation | null>(null);
  const settle = useCallback(() => setRevoked(null), []);
  useEffect(() => {
    function inspect(error: unknown) {
      if (!isAPIError(error)) return;
      const detail = problemDetail(error.body, RefusalDetailSchema);
      if (detail === null) return;
      const code = typeof detail === 'string' ? detail : detail.code;
      const revocation =
        error.status === 401 && SESSION_CODES.has(code)
          ? 'session'
          : error.status === 404 && code === 'workspace_not_found'
            ? 'workspace'
            : null;
      if (revocation === null) return;
      setRevoked((current) => (current === 'session' ? current : revocation));
      client.clear();
    }
    const queries = client.getQueryCache().subscribe((event) => {
      if (event.type === 'updated' && event.action.type === 'error')
        inspect(event.query.state.error);
    });
    const mutations = client.getMutationCache().subscribe((event) => {
      if (event.type === 'updated' && event.action.type === 'error')
        inspect(event.mutation.state.error);
    });
    return () => {
      queries();
      mutations();
    };
  }, [client]);
  return { revoked, settle };
}
