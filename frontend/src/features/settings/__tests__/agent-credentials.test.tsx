import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import { TestAuthProvider } from '@/__tests__/test-app';
import { renderWithProviders } from '@/__tests__/test-utils';
import { apiTokensAPI, type DelegatedCredentialSummary } from '@/lib/api/endpoints/api-tokens';
import { type RunListItem, runsAPI } from '@/lib/api/endpoints/runs';
import { APIError, ValidationError } from '@/lib/api/errors';
import { fixtureRunSummaryFields } from '@/lib/validation/__tests__/series-fixtures';
import AgentCredentialsView from '../agent-credentials-view';

const access = vi.hoisted(() => ({
  role: 'scientist',
  scopeKey: 'person:workspace',
  isSwitching: false,
}));
vi.mock(
  '@/lib/api/endpoints/api-tokens',
  () =>
    ({
      apiTokensAPI: { list: vi.fn(), create: vi.fn(), revoke: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/api-tokens')>
);
vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({ runsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/runs')
    >
);
const signedInAs = () => ({
  scopeKey: access.scopeKey,
  isSwitching: access.isSwitching,
  role: access.role,
  workspaceId: 'w',
  workspaceName: 'Upstream',
});

const live: DelegatedCredentialSummary = {
  id: 'aaaaaaaa-1111-4222-8333-444444444444',
  name: 'Nightly reporter',
  fingerprint: '0123456789abcdef',
  workspace_id: 'bbbbbbbb-1111-4222-8333-444444444444',
  role_ceiling: 'viewer',
  resource_mode: 'workspace',
  scopes: ['data:read', 'experiments:read'],
  run_ids: [],
  includes_future_study_runs: true,
  status: 'active',
  issued_at: '2026-09-01T00:00:00Z',
  expires_at: '2026-10-01T00:00:00Z',
  revoked_at: null,
  last_used_at: '2026-09-05T09:00:00Z',
};
const dead: DelegatedCredentialSummary = {
  ...live,
  id: 'cccccccc-1111-4222-8333-444444444444',
  name: 'Retired scraper',
  fingerprint: 'fedcba9876543210',
  resource_mode: 'runs',
  run_ids: ['dddddddd-1111-4222-8333-444444444444'],
  includes_future_study_runs: false,
  status: 'revoked',
  revoked_at: '2026-09-04T00:00:00Z',
  last_used_at: null,
};

beforeEach(() => {
  vi.clearAllMocks();
  access.role = 'scientist';
  access.scopeKey = 'person:workspace';
  access.isSwitching = false;
  vi.mocked(runsAPI.list).mockResolvedValue({ runs: [], total: 0, limit: 50, offset: 0 });
  vi.mocked(apiTokensAPI.list).mockResolvedValue({ credentials: [live, dead] });
});

it('refuses a technician with the backend rule before asking the server', async () => {
  access.role = 'technician';
  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });
  expect(
    screen.getByText(
      'Only a scientist or admin of this workspace can mint, list or revoke agent credentials.'
    )
  ).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'New credential' })).toBeNull();
  expect(apiTokensAPI.list).not.toHaveBeenCalled();
});

it('shows the read failure and retries instead of claiming nothing was minted', async () => {
  vi.mocked(apiTokensAPI.list).mockRejectedValueOnce(new APIError(503, 'Unavailable'));
  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });
  expect(
    await screen.findByText('The server is unavailable. Try again shortly.')
  ).toBeInTheDocument();
  expect(
    screen.queryByText('No agent credential has been minted for you in this workspace.')
  ).toBeNull();

  await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('row', { name: /Nightly reporter/ })).toBeInTheDocument();
});

it('names a refusal the server gave for the credential list', async () => {
  vi.mocked(apiTokensAPI.list).mockRejectedValueOnce(
    new APIError(403, 'Forbidden', { detail: { code: 'human_session_required' } })
  );
  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });
  expect(
    await screen.findByText('Only a signed-in person can mint, list or revoke a credential.')
  ).toBeInTheDocument();
});

it('lists the fingerprint, reach, scopes, expiry, last use and revoked state', async () => {
  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });
  const row = await screen.findByRole('row', { name: /Nightly reporter/ });
  expect(row).toHaveTextContent('0123456789abcdef');
  expect(row).toHaveTextContent('Whole workspace');
  expect(row).toHaveTextContent('Read runs and measurements, Read experiments');
  expect(row).toHaveTextContent('Active');

  const revoked = screen.getByRole('row', { name: /Retired scraper/ });
  expect(revoked).toHaveTextContent('Revoked');
  expect(revoked).toHaveTextContent('1 run');
  expect(revoked).toHaveTextContent('Never');
  expect(screen.queryByRole('button', { name: 'Revoke Retired scraper' })).toBeNull();
});

it('labels unknown credential values without offering revocation', async () => {
  vi.mocked(apiTokensAPI.list).mockResolvedValueOnce({
    credentials: [
      {
        ...live,
        status: 'suspended' as DelegatedCredentialSummary['status'],
        resource_mode: 'selected_studies' as DelegatedCredentialSummary['resource_mode'],
        scopes: ['data:read', 'toString' as DelegatedCredentialSummary['scopes'][number]],
      },
    ],
  });

  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });

  const row = await screen.findByRole('row', { name: /Nightly reporter/ });
  expect(row).toHaveTextContent('Unknown status');
  expect(row).toHaveTextContent('Unknown reach');
  expect(row).toHaveTextContent('Read runs and measurements, Unknown scope');
  expect(screen.queryByRole('button', { name: 'Revoke Nightly reporter' })).toBeNull();
});

it('counts a credential of unknown status toward the limit of 20', async () => {
  const held = Array.from({ length: 19 }, (_, index) => ({
    ...live,
    id: `aaaaaaaa-1111-4222-8333-${String(index).padStart(12, '0')}`,
    name: `Agent ${index}`,
  }));
  vi.mocked(apiTokensAPI.list).mockResolvedValueOnce({
    credentials: [
      ...held,
      {
        ...live,
        id: 'aaaaaaaa-1111-4222-8333-999999999999',
        name: 'Suspended agent',
        status: 'suspended' as DelegatedCredentialSummary['status'],
      },
    ],
  });

  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });

  await screen.findByRole('row', { name: /Suspended agent/ });
  expect(screen.getByRole('button', { name: 'New credential' })).toBeDisabled();
});

it('shows a minted secret once, then discards it with no way back', async () => {
  const user = userEvent.setup();
  const secret = `fp_${'a'.repeat(43)}`;
  vi.mocked(apiTokensAPI.create).mockResolvedValue({
    credential: { ...live, name: 'Fresh agent' },
    secret,
    secret_available: true,
  });
  const client = createTestQueryClient();
  render(
    <QueryClientProvider client={client}>
      <TestAuthProvider auth={signedInAs}>
        <AgentCredentialsView />
      </TestAuthProvider>
    </QueryClientProvider>
  );
  await screen.findByRole('row', { name: /Nightly reporter/ });

  await user.click(screen.getByRole('button', { name: 'New credential' }));
  await user.type(screen.getByLabelText('Name'), 'Fresh agent');
  await user.click(screen.getByRole('button', { name: 'Mint credential' }));

  expect(await screen.findByText('You will not see this again')).toBeInTheDocument();
  expect(screen.getByLabelText('Secret')).toHaveValue(secret);
  const [body] = vi.mocked(apiTokensAPI.create).mock.calls[0];
  expect(body).toEqual({
    name: 'Fresh agent',
    scopes: ['data:read'],
    role_ceiling: 'viewer',
    resource_mode: 'workspace',
    run_ids: [],
    expires_in_days: 30,
  });

  const held = () =>
    client
      .getMutationCache()
      .getAll()
      .filter((mutation) => JSON.stringify(mutation.state.data ?? null).includes(secret));
  expect(held()).toHaveLength(1);

  await user.click(screen.getByRole('button', { name: 'Done' }));
  await waitFor(() => expect(screen.queryByLabelText('Secret')).toBeNull());
  expect(screen.queryByText(secret)).toBeNull();
  await waitFor(() => expect(held()).toHaveLength(0));
  expect(
    JSON.stringify(
      client
        .getQueryCache()
        .getAll()
        .map((query) => query.state.data)
    )
  ).not.toContain(secret);
});

it('mints under one idempotency key and says a replay carries no secret', async () => {
  const user = userEvent.setup();
  vi.mocked(apiTokensAPI.create).mockResolvedValue({
    credential: { ...live, name: 'Replayed agent' },
    secret: null,
    secret_available: false,
  });
  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });
  await screen.findByRole('row', { name: /Nightly reporter/ });

  await user.click(screen.getByRole('button', { name: 'New credential' }));
  await user.type(screen.getByLabelText('Name'), 'Replayed agent');
  await user.click(screen.getByRole('button', { name: 'Mint credential' }));

  expect(await screen.findByText('This request had already been answered')).toBeInTheDocument();
  expect(screen.queryByLabelText('Secret')).toBeNull();
  const [, key] = vi.mocked(apiTokensAPI.create).mock.calls[0];
  expect(key).toMatch(/^ui-[0-9a-f-]{36}$/);
});

it('refuses the experiment draft scope under a ceiling below scientist', async () => {
  const user = userEvent.setup();
  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });
  await screen.findByRole('row', { name: /Nightly reporter/ });

  await user.click(screen.getByRole('button', { name: 'New credential' }));
  await user.type(screen.getByLabelText('Name'), 'Drafting agent');
  await user.click(screen.getByLabelText('Draft planned experiments'));
  await user.selectOptions(screen.getByLabelText('Role ceiling'), 'technician');
  await user.click(screen.getByRole('button', { name: 'Mint credential' }));

  expect(
    await screen.findByText('The experiment draft scope needs a scientist ceiling.')
  ).toBeInTheDocument();
  expect(apiTokensAPI.create).not.toHaveBeenCalled();
});

it('refuses a fixed-run credential with no runs chosen before it reaches the server', async () => {
  const user = userEvent.setup();
  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });
  await screen.findByRole('row', { name: /Nightly reporter/ });

  await user.click(screen.getByRole('button', { name: 'New credential' }));
  await user.type(screen.getByLabelText('Name'), 'Bounded agent');
  await user.selectOptions(screen.getByLabelText('Reach'), 'runs');
  await user.click(screen.getByRole('button', { name: 'Mint credential' }));

  expect(await screen.findByText('Choose 1 to 12 distinct runs.')).toBeInTheDocument();
  expect(apiTokensAPI.create).not.toHaveBeenCalled();
});

it('revokes only after the confirmation is accepted', async () => {
  const user = userEvent.setup();
  vi.mocked(apiTokensAPI.revoke).mockResolvedValue({ ...live, status: 'revoked' });
  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });
  await screen.findByRole('row', { name: /Nightly reporter/ });

  await user.click(screen.getByRole('button', { name: 'Revoke Nightly reporter' }));
  await user.click(await screen.findByRole('button', { name: 'Keep it' }));
  expect(apiTokensAPI.revoke).not.toHaveBeenCalled();

  await user.click(screen.getByRole('button', { name: 'Revoke Nightly reporter' }));
  await user.click(await screen.findByRole('button', { name: 'Revoke' }));
  await waitFor(() => expect(apiTokensAPI.revoke).toHaveBeenCalledWith(live.id));
});

it('names the server message when the workspace is already at its ceiling', async () => {
  const user = userEvent.setup();
  vi.mocked(apiTokensAPI.create).mockRejectedValue(
    new APIError(409, 'Conflict', { detail: { code: 'delegated_credential_limit_reached' } })
  );
  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });
  await screen.findByRole('row', { name: /Nightly reporter/ });

  await user.click(screen.getByRole('button', { name: 'New credential' }));
  await user.type(screen.getByLabelText('Name'), 'One too many');
  await user.click(screen.getByRole('button', { name: 'Mint credential' }));

  expect(
    await screen.findByText(/already holds the maximum of 20 active credentials/)
  ).toBeInTheDocument();
});

it('clears the failed attempt when opening a new create dialog', async () => {
  const user = userEvent.setup();
  vi.mocked(apiTokensAPI.create).mockRejectedValue(new APIError(429, 'Too Many Requests'));
  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });
  await user.click(screen.getByRole('button', { name: 'New credential' }));
  await user.type(screen.getByLabelText('Name'), 'Attempt');
  await user.click(screen.getByRole('button', { name: 'Mint credential' }));
  expect(
    await screen.findByText('Too many requests. Wait before trying again.')
  ).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Cancel' }));
  await user.click(screen.getByRole('button', { name: 'New credential' }));
  expect(screen.queryByText('Too many requests. Wait before trying again.')).toBeNull();
  expect(screen.getByLabelText('Name')).toHaveValue('');
});

it('tells the holder to inspect the list after an unreadable create response', async () => {
  const user = userEvent.setup();
  vi.mocked(apiTokensAPI.create).mockRejectedValue(new ValidationError('Invalid response', []));
  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });
  await user.click(screen.getByRole('button', { name: 'New credential' }));
  await user.type(screen.getByLabelText('Name'), 'Attempt');
  await user.click(screen.getByRole('button', { name: 'Mint credential' }));
  expect(
    await screen.findByText(
      'The server’s answer could not be read. Check the credential list before retrying.'
    )
  ).toBeInTheDocument();
  expect(screen.queryByText('The credential was not minted.')).toBeNull();
});

it('reports clipboard refusal while keeping the secret selectable', async () => {
  const user = userEvent.setup();
  vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('Denied'));
  const secret = `fp_${'a'.repeat(43)}`;
  vi.mocked(apiTokensAPI.create).mockResolvedValue({
    credential: live,
    secret,
    secret_available: true,
  });
  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });
  await user.click(screen.getByRole('button', { name: 'New credential' }));
  await user.type(screen.getByLabelText('Name'), 'Attempt');
  await user.click(screen.getByRole('button', { name: 'Mint credential' }));
  await user.click(await screen.findByRole('button', { name: 'Copy' }));
  expect(
    await screen.findByText('Copy failed — select the field and copy it by hand.')
  ).toBeInTheDocument();
  expect(screen.getByLabelText('Secret')).toHaveValue(secret);
});

it('pages fixed runs, names checkboxes, and never reuses another workspace page', async () => {
  const user = userEvent.setup();
  const run: RunListItem = {
    ...fixtureRunSummaryFields,
    id: dead.run_ids[0],
    name: 'Run 51',
    status: 'completed',
    data_revision: '0',
    timezone: 'UTC',
    run_start_ts_utc: null,
    run_end_ts_utc: null,
    created_at: '2026-09-01T00:00:00Z',
    experiment_id: null,
    experiment_name: null,
  };
  const firstPage = Array.from({ length: 50 }, (_, index) => ({
    ...run,
    id: `00000000-0000-4000-8000-${String(index + 1).padStart(12, '0')}`,
    name: `Run ${index + 1}`,
  }));
  vi.mocked(runsAPI.list).mockResolvedValue({ runs: firstPage, total: 51, limit: 50, offset: 0 });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: 300000 } },
  });
  const view = render(
    <QueryClientProvider client={client}>
      <TestAuthProvider auth={signedInAs}>
        <AgentCredentialsView />
      </TestAuthProvider>
    </QueryClientProvider>
  );
  await user.click(screen.getByRole('button', { name: 'New credential' }));
  expect(screen.getByRole('checkbox', { name: 'Read runs and measurements' })).toBeChecked();
  await user.selectOptions(screen.getByLabelText('Reach'), 'runs');
  await screen.findByText('Page 1 of 2');
  vi.mocked(runsAPI.list).mockResolvedValue({ runs: [run], total: 51, limit: 50, offset: 50 });
  await user.click(screen.getByRole('button', { name: 'Next runs' }));
  await user.click(await screen.findByRole('checkbox', { name: 'Run 51' }));
  expect(screen.getByRole('checkbox', { name: 'Run 51' })).toBeChecked();
  expect(runsAPI.list).toHaveBeenLastCalledWith({ limit: 50, offset: 50 }, expect.anything());
  await user.click(screen.getByRole('button', { name: 'Cancel' }));
  access.scopeKey = 'person:second-workspace';
  vi.mocked(runsAPI.list).mockResolvedValue({ runs: [], total: 0, limit: 50, offset: 0 });
  view.rerender(
    <QueryClientProvider client={client}>
      <TestAuthProvider auth={signedInAs}>
        <AgentCredentialsView />
      </TestAuthProvider>
    </QueryClientProvider>
  );
  await user.click(screen.getByRole('button', { name: 'New credential' }));
  await user.selectOptions(screen.getByLabelText('Reach'), 'runs');
  expect(await screen.findByText('This workspace holds no runs yet.')).toBeInTheDocument();
  expect(screen.queryByRole('checkbox', { name: 'Run 51' })).toBeNull();
  expect(client.getQueryData(['agent-credential-runs', access.scopeKey, 0])).toEqual({
    runs: [],
    total: 0,
    limit: 50,
    offset: 0,
  });
});

it('shows a read failure instead of claiming the workspace has no runs', async () => {
  const user = userEvent.setup();
  vi.mocked(runsAPI.list).mockRejectedValue(new APIError(503, 'Unavailable'));
  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });
  await user.click(screen.getByRole('button', { name: 'New credential' }));
  await user.selectOptions(screen.getByLabelText('Reach'), 'runs');
  expect(
    await screen.findByText('The server is unavailable. Try again shortly.')
  ).toBeInTheDocument();
  expect(screen.queryByText('This workspace holds no runs yet.')).toBeNull();

  const calls = vi.mocked(runsAPI.list).mock.calls.length;
  await user.click(screen.getByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(vi.mocked(runsAPI.list).mock.calls.length).toBeGreaterThan(calls));
});

it('keeps run requests closed during a workspace switch', async () => {
  const user = userEvent.setup();
  access.isSwitching = true;
  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });
  await user.click(screen.getByRole('button', { name: 'New credential' }));
  await user.selectOptions(screen.getByLabelText('Reach'), 'runs');
  expect(screen.getByText('Loading runs…')).toBeInTheDocument();
  expect(runsAPI.list).not.toHaveBeenCalled();
});

it('hides export:read from a non-admin scientist and offers it off-by-default to a workspace admin', async () => {
  const user = userEvent.setup();
  const secret = `fp_${'b'.repeat(43)}`;
  vi.mocked(apiTokensAPI.create).mockResolvedValue({
    credential: { ...live, name: 'Export agent', scopes: ['data:read', 'export:read'] },
    secret,
    secret_available: true,
  });

  const scientistView = await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });
  await screen.findByRole('row', { name: /Nightly reporter/ });
  await user.click(screen.getByRole('button', { name: 'New credential' }));
  expect(screen.queryByLabelText('Export scientific bundles')).toBeNull();
  scientistView.unmount();

  access.role = 'admin';
  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });
  await screen.findByRole('row', { name: /Nightly reporter/ });
  await user.click(screen.getByRole('button', { name: 'New credential' }));

  const exportBox = screen.getByRole('checkbox', { name: 'Export scientific bundles' });
  expect(exportBox).not.toBeChecked();
  const ceilingOptions = Array.from(
    screen.getByLabelText('Role ceiling').querySelectorAll('option')
  ).map((option) => option.getAttribute('value'));
  expect(ceilingOptions).toEqual(['viewer', 'technician', 'scientist']);

  await user.type(screen.getByLabelText('Name'), 'Export agent');
  await user.click(exportBox);
  await user.selectOptions(screen.getByLabelText('Role ceiling'), 'scientist');
  await user.click(screen.getByRole('button', { name: 'Mint credential' }));

  expect(await screen.findByLabelText('Secret')).toHaveValue(secret);
  const [body] = vi.mocked(apiTokensAPI.create).mock.calls[0];
  expect(body).toEqual({
    name: 'Export agent',
    scopes: ['data:read', 'export:read'],
    role_ceiling: 'scientist',
    resource_mode: 'workspace',
    run_ids: [],
    expires_in_days: 30,
  });
});

it('renders export:read label on listed credentials', async () => {
  vi.mocked(apiTokensAPI.list).mockResolvedValueOnce({
    credentials: [{ ...live, scopes: ['export:read'] }],
  });
  await renderWithProviders(<AgentCredentialsView />, { auth: signedInAs });
  const row = await screen.findByRole('row', { name: /Nightly reporter/ });
  expect(row).toHaveTextContent('Export scientific bundles');
});
