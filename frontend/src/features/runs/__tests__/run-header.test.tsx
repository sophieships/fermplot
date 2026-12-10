import { screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import { renderWithProviders } from '@/__tests__/test-utils';
import { RunHeader } from '@/features/runs/components/run-header';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace', principal: null }),
}));

const relativeRun = runDetailFixture({
  id: 'run-relative',
  name: 'Relative hours only',
  description: null,
  data_revision: '3',
  duration_hours: 48,
});

describe('RunHeader', () => {
  it('shows the stored duration of a run without an origin', async () => {
    await renderWithProviders(
      <RunHeader run={relativeRun} workspaceRole="viewer" onArchived={() => {}} />
    );

    expect(screen.getByText('Duration')).toBeInTheDocument();
    expect(screen.getByText('48 h')).toBeInTheDocument();
    expect(screen.queryByText('Started')).not.toBeInTheDocument();
  });
});
