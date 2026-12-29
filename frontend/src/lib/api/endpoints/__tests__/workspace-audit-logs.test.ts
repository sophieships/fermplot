// @vitest-environment happy-dom

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse as json } from '@/__tests__/json-response';
import { type AuditLogListResponse, workspaceAuditLogsAPI } from '../workspace-audit-logs';

global.fetch = vi.fn();
Object.defineProperty(window, 'location', {
  value: { origin: 'http://localhost:3100' },
  writable: true,
});

const WORKSPACE = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';

const sampleResponse: AuditLogListResponse = {
  total: 1,
  has_more: false,
  logs: [
    {
      id: 42,
      event_time: '2026-09-10T14:30:00Z',
      actor: 'admin@lab.org',
      action: 'update',
      target_type: 'run',
      target_id: 'aaaaaaaa-1111-4222-8333-444444444444',
      workspace_id: WORKSPACE,
      request_id: 'req-1234',
      ip_address: '10.0.0.1',
      user_agent: 'fermplot-ui',
      before_json: { name: 'Old run' },
      after_json: { name: 'New run' },
      change_reason: 'correction',
      change_reason_note: 'Fixed batch name',
    },
  ],
};

beforeEach(() => {
  vi.mocked(fetch).mockReset();
});

describe('workspaceAuditLogsAPI', () => {
  it('lists audit logs with cleaned query parameters and workspace header', async () => {
    vi.mocked(fetch).mockResolvedValue(json(sampleResponse));

    const result = await workspaceAuditLogsAPI.list(
      {
        actor: '  admin@lab.org  ',
        action: 'update',
        target_type: 'run',
        target_id: '  ',
        change_reason: 'correction',
        from_date: '2026-09-01T00:00:00Z',
        to_date: null,
        limit: 25,
        offset: 50,
      },
      { workspaceId: WORKSPACE }
    );

    expect(result).toEqual(sampleResponse);
    const [rawUrl, init] = vi.mocked(fetch).mock.calls[0];
    const url = new URL(String(rawUrl));
    expect(url.pathname).toBe('/api/workspace-audit-logs');
    expect(url.searchParams.get('actor')).toBe('admin@lab.org');
    expect(url.searchParams.get('action')).toBe('update');
    expect(url.searchParams.get('target_type')).toBe('run');
    expect(url.searchParams.has('target_id')).toBe(false);
    expect(url.searchParams.get('change_reason')).toBe('correction');
    expect(url.searchParams.get('from_date')).toBe('2026-09-01T00:00:00Z');
    expect(url.searchParams.has('to_date')).toBe(false);
    expect(url.searchParams.get('limit')).toBe('25');
    expect(url.searchParams.get('offset')).toBe('50');
    expect(url.searchParams.has('format')).toBe(false);
    expect(new Headers(init?.headers).get('X-Workspace-ID')).toBe(WORKSPACE);
    expect(init?.cache).toBe('no-store');
  });

  it('downloads CSV with format=csv, active filters, and parsed filename', async () => {
    vi.mocked(fetch).mockResolvedValue(
      new Response('id,actor\n42,admin@lab.org\n', {
        status: 200,
        headers: {
          'Content-Type': 'text/csv; charset=utf-8',
          'Content-Disposition': 'attachment; filename="workspace_audit_logs.csv"',
        },
      })
    );

    const download = await workspaceAuditLogsAPI.exportCsv(
      {
        actor: 'admin@lab.org',
        action: 'delete',
        target_type: 'experiment',
        target_id: 'exp-1',
        change_reason: 'cleanup',
        from_date: '2026-09-01T00:00:00Z',
        to_date: '2026-09-30T23:59:59.999Z',
      },
      { workspaceId: WORKSPACE }
    );

    expect(download.filename).toBe('workspace_audit_logs.csv');
    expect(await download.blob.text()).toContain('admin@lab.org');

    const [rawUrl, init] = vi.mocked(fetch).mock.calls[0];
    const url = new URL(String(rawUrl));
    expect(url.pathname).toBe('/api/workspace-audit-logs');
    expect(url.searchParams.get('format')).toBe('csv');
    expect(url.searchParams.get('actor')).toBe('admin@lab.org');
    expect(url.searchParams.get('action')).toBe('delete');
    expect(url.searchParams.get('target_type')).toBe('experiment');
    expect(url.searchParams.get('target_id')).toBe('exp-1');
    expect(url.searchParams.get('change_reason')).toBe('cleanup');
    expect(url.searchParams.get('from_date')).toBe('2026-09-01T00:00:00Z');
    expect(url.searchParams.get('to_date')).toBe('2026-09-30T23:59:59.999Z');
    expect(new Headers(init?.headers).get('X-Workspace-ID')).toBe(WORKSPACE);
    expect(init?.cache).toBe('no-store');
  });
});
