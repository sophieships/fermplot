import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import DashboardView from '@/features/dashboard/dashboard-view';

vi.mock('@/features/dashboard/components/experiments-overview', () => ({
  ExperimentsOverview: () => null,
}));
vi.mock('@/features/dashboard/components/needs-attention', () => ({ NeedsAttention: () => null }));
vi.mock('@/features/dashboard/components/recent-activity', () => ({ RecentActivity: () => null }));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    principal: {
      active_workspace: {
        name: 'Public example',
        dataset_citation: {
          authors: ['Ada Chen', 'Dana Morris'],
          title: 'Readings from a public experiment',
          year: 2022,
          publisher: 'Zenodo',
          doi: '10.5281/zenodo.12345',
          license: 'CC BY 4.0',
        },
      },
    },
  }),
}));

it('displays the workspace dataset attribution', () => {
  render(<DashboardView />);
  expect(screen.getByRole('heading', { name: 'Public example' })).toBeInTheDocument();
  const link = screen.getByRole('link', { name: '10.5281/zenodo.12345' });
  expect(link).toHaveAttribute('href', 'https://doi.org/10.5281/zenodo.12345');
  expect(link.closest('p')).toHaveTextContent(
    'Ada Chen, Dana Morris (2022). Readings from a public experiment. Zenodo. 10.5281/zenodo.12345. CC BY 4.0.'
  );
});
