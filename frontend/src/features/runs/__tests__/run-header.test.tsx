import { screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { RunHeader } from '@/features/runs/components/run-header';
import type { RunDetail } from '@/lib/api/endpoints/runs';
import { renderWithProviders } from './test-utils';

vi.mock('@/lib/navigation', () => import('@/__tests__/navigation-mock'));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace', principal: null }),
}));

const relativeRun: RunDetail = {
  description: null,
  server_release: null,
  timezone: null,
  organism: null,
  strain: null,
  experiment_id: null,
  id: 'run-relative',
  name: 'Relative hours only',
  status: 'completed',
  has_curated_generation: true,
  catalog_fingerprint: 'a'.repeat(64),
  data_revision: '3',
  origin_ts_utc: null,
  origin_kind: null,
  run_start_ts_utc: null,
  run_end_ts_utc: null,
  duration_hours: 48,
  metadata: {},
  created_at: '2026-08-17T00:00:00Z',
  updated_at: '2026-08-17T00:00:00Z',
};

describe('RunHeader', () => {
  it('shows the stored duration of a run without an origin', () => {
    renderWithProviders(
      <RunHeader run={relativeRun} workspaceRole="viewer" onArchived={() => {}} />
    );

    expect(screen.getByText('Duration')).toBeInTheDocument();
    expect(screen.getByText('48 h')).toBeInTheDocument();
    expect(screen.queryByText('Started')).not.toBeInTheDocument();
  });
});
