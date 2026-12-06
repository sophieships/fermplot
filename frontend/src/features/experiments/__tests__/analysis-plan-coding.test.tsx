import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { testQueryWrapper } from '@/__tests__/query-client';
import { makeQueryClient } from '@/lib/query-client';
import { DesignAnalysisPlanPanel } from '../components/design-analysis-plan-panel';
import {
  experiment,
  initial,
  plan,
  respond,
  revisionReceipt,
  setupRequests,
} from './analysis-plan-fixtures';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace' }),
}));

afterEach(() => vi.unstubAllGlobals());

it('shows a factor suggestion, saves a coding, and clears it to use the suggestion', async () => {
  const factorId = 'dddddddd-1111-4222-8333-444444444444';
  const document = {
    schema_version: 1,
    factor_codings: [{ factor_id: factorId, coding: 'categories' as const }],
  };
  const current = {
    ...initial,
    revision: 2,
    document,
    changed_fields: [
      { path: '/document/factor_codings', before: null, after: document.factor_codings },
    ],
  };
  let revision = 1;
  const { writes } = setupRequests({
    read: () =>
      respond({
        ...plan,
        current: revision === 2 ? current : initial,
        revisions: revision === 2 ? [current] : [initial],
        effects_factor_coding_suggestions: [
          { factor_id: factorId, name: 'Dose', coding: 'number' },
        ],
      }),
    write: () => {
      revision += 1;
      return revisionReceipt();
    },
  });
  const user = userEvent.setup();
  render(<DesignAnalysisPlanPanel experimentId={experiment.id} active readOnlyReason={null} />, {
    wrapper: testQueryWrapper(makeQueryClient()),
  });
  await user.click(await screen.findByRole('button', { name: 'Revise' }));
  const dialog = within(screen.getByRole('dialog', { name: 'Revise analysis plan' }));
  const select = dialog.getByRole('combobox', { name: 'Dose' });
  expect(select).toHaveDisplayValue('Number (suggested)');
  await user.selectOptions(select, 'categories');
  await user.click(dialog.getByRole('button', { name: 'Save changes' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(JSON.parse(String(writes()[0]?.body))).toEqual({ document });
  expect(await screen.findByText('Factor coding: Not set → Dose (Categories)')).toBeVisible();

  await user.click(await screen.findByRole('button', { name: 'Revise' }));
  const reopened = within(screen.getByRole('dialog', { name: 'Revise analysis plan' }));
  const coding = reopened.getByRole('combobox', { name: 'Dose' });
  expect(coding).toHaveDisplayValue('Categories');
  await user.selectOptions(coding, '');
  expect(coding).toHaveDisplayValue('Number (suggested)');
  await user.click(reopened.getByRole('button', { name: 'Save changes' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(JSON.parse(String(writes()[1]?.body))).toEqual({ document: { schema_version: 1 } });
});
