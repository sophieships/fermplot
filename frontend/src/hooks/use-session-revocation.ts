'use client';

import { useEffect, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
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

export function useSessionRevocation(): boolean {
  const client = useQueryClient();
  const [revoked, setRevoked] = useState(false);
  useEffect(() => {
    function inspect(error: unknown) {
      if (!isAPIError(error)) return;
      const detail = problemDetail(error.body, RefusalDetailSchema);
      if (detail === null) return;
      const code = typeof detail === 'string' ? detail : detail.code;
      if (
        (error.status === 401 && SESSION_CODES.has(code)) ||
        (error.status === 404 && code === 'workspace_not_found')
      ) {
        setRevoked(true);
        client.clear();
      }
    }
    const queries = client.getQueryCache().subscribe((event) => {
      if (event.type === 'updated' && event.action.type === 'error') inspect(event.query.state.error);
    });
    const mutations = client.getMutationCache().subscribe((event) => {
      if (event.type === 'updated' && event.action.type === 'error') inspect(event.mutation.state.error);
    });
    return () => {
      queries();
      mutations();
    };
  }, [client]);
  return revoked;
}
