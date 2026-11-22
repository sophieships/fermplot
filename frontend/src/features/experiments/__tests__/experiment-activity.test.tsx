import { screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { ExperimentActivity } from '../components/experiment-activity';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

vi.mock('@/lib/api/endpoints/experiments', () => ({
  experimentsAPI: { activity: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiments')>);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace' }),
}));

it('labels recorded design and assignment fields in words', async () => {
  vi.mocked(experimentsAPI.activity).mockResolvedValue({
    changes: [
      {
        id: '11111111-2222-4333-8444-555555555555',
        sequence: '1',
        operation: 'experiment.units.edit',
        actor: 'Ana',
        actor_principal_id: null,
        reason: null,
        request_id: null,
        receipt_id: null,
        delegated_credential: null,
        record_revision: '1',
        context_revision: '1',
        changed_fields: ['units', 'bindings'],
        before: {
          units: { 'unit-key': { name: 'Unit 1', ph_setpoint: 6.8, unit_id: 'old-unit' } },
          bindings: {},
        },
        after: {
          units: { 'unit-key': { name: 'Unit 1', ph_setpoint: 7.1, unit_id: 'new-unit' } },
          bindings: { 'run-1': { experiment_id: 'experiment-1' } },
        },
        digest: 'd'.repeat(64),
        created_at: '2026-08-03T09:00:00Z',
      },
    ],
    total: 1,
    limit: 20,
    offset: 0,
  });
  renderWithProviders(<ExperimentActivity experimentId="experiment-1" />);

  expect(await screen.findByText(/^pH setpoint:/)).toBeInTheDocument();
  expect(screen.getByText(/^Unit ID: old-unit/)).toBeInTheDocument();
  expect(screen.getByText(/^Experiment ID: Not set/)).toBeInTheDocument();
});

it('marks the change a delegated credential made with its name', async () => {
  const change = {
    sequence: '1',
    actor: 'Ana',
    actor_principal_id: null,
    reason: null,
    request_id: null,
    receipt_id: null,
    record_revision: '1',
    context_revision: '1',
    changed_fields: ['name'],
    before: { name: 'Feed screen' },
    after: { name: 'Reviewed screen' },
    digest: 'd'.repeat(64),
    created_at: '2026-08-03T09:00:00Z',
  };
  vi.mocked(experimentsAPI.activity).mockResolvedValue({
    changes: [
      {
        ...change,
        id: '11111111-2222-4333-8444-555555555551',
        operation: 'experiment.update',
        delegated_credential: null,
      },
      {
        ...change,
        id: '11111111-2222-4333-8444-555555555552',
        operation: 'experiment.create',
        delegated_credential: {
          id: '11111111-2222-4333-8444-555555555553',
          name: 'planning agent',
        },
      },
    ],
    total: 2,
    limit: 20,
    offset: 0,
  });
  renderWithProviders(<ExperimentActivity experimentId="experiment-1" />);

  const [reviewed, drafted] = await screen.findAllByRole('listitem');
  expect(within(drafted).getByText('Agent credential: planning agent')).toBeInTheDocument();
  expect(within(reviewed).queryByText(/Agent credential/)).not.toBeInTheDocument();
});
