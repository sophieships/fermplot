import { useQuery } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import {
  type WorkspaceAuditLogParams,
  workspaceAuditLogsAPI,
} from '@/lib/api/endpoints/workspace-audit-logs';
import { isAPIError } from '@/lib/api/errors';
import { problemCode, SHARED_REFUSALS } from '@/lib/api/problem';
import { downloadFile } from '@/lib/download';
import { useCurrentUser } from '@/providers/auth-provider';

const WORKSPACE_AUDIT_LOGS_KEY = 'workspace-audit-logs';
export const WORKSPACE_ADMIN_REQUIRED =
  'Only an admin of this workspace can view or export workspace audit logs.';

const AUDIT_MESSAGES: Record<string, string> = {
  ...SHARED_REFUSALS,
  workspace_permission_denied: WORKSPACE_ADMIN_REQUIRED,
};

export function auditLogError(error: unknown, fallback: string): string {
  if (!isAPIError(error)) return fallback;
  if (error.status === 429) return 'Too many requests. Wait before trying again.';
  const code = problemCode(error.body);
  return (code && AUDIT_MESSAGES[code]) || fallback;
}

export function useWorkspaceAuditLogs(params: WorkspaceAuditLogParams, enabled: boolean) {
  const { scopeKey, isSwitching } = useCurrentUser();
  return useQuery({
    queryKey: [WORKSPACE_AUDIT_LOGS_KEY, scopeKey, params],
    queryFn: ({ signal }) => workspaceAuditLogsAPI.list(params, { signal }),
    enabled: enabled && !isSwitching,
    staleTime: 0,
    retry: false,
  });
}

export function useAuditLogExport() {
  const [isExporting, setIsExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const controller = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  const running = useRef(false);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      controller.current?.abort();
    };
  }, []);

  async function exportCsv(params: WorkspaceAuditLogParams): Promise<void> {
    if (running.current) return;
    running.current = true;
    setIsExporting(true);
    setError(null);
    const active = new AbortController();
    controller.current = active;
    try {
      const file = await workspaceAuditLogsAPI.exportCsv(params, { signal: active.signal });
      if (!mounted.current || active.signal.aborted) return;
      downloadFile(file.blob, file.filename ?? 'workspace_audit_logs.csv');
    } catch (failure) {
      if (!mounted.current || active.signal.aborted) return;
      setError(auditLogError(failure, 'The audit log CSV could not be exported.'));
    } finally {
      running.current = false;
      if (mounted.current && !active.signal.aborted) setIsExporting(false);
    }
  }

  return {
    exportCsv,
    isExporting,
    error,
    clearError: () => setError(null),
  };
}
