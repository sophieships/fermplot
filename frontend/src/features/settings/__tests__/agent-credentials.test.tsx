import { QueryClient } from '@tanstack/react-query';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import { inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { runListItemFixture } from '@/__tests__/fixtures/run';
import { renderApp } from '@/__tests__/test-app';
import type { TestUser } from '@/__tests__/test-auth';
import type { DelegatedCredentialSummary } from '@/lib/api/endpoints/api-tokens';
import AgentCredentialsView from '../agent-credentials-view';

const signedInAs = {
  role: 'scientist',
  workspaceId: 'w',
  workspaceName: 'Upstream',
} satisfies TestUser;

let api: ReturnType<typeof stubApiFetch>;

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

const mints = () => api.requestsTo('post', '/api/api-tokens');
const runReads = () => api.requestsTo('get', '/api/runs');
const runPage = (runs: ReturnType<typeof runListItemFixture>[], total: number, offset = 0) => ({
  runs,
  total,
  limit: 50,
  offset,
});

beforeEach(() => {
  api = stubApiFetch();
  api.on('get', '/api/runs', runPage([], 0));
  api.on('get', '/api/api-tokens', { credentials: [live, dead] });
});

const openView = (auth: TestUser = {}) =>
  renderApp(<AgentCredentialsView />, { auth: { ...signedInAs, ...auth } });

/** Opens the create dialog and mints under `name`, after `choose` fills in the rest. */
async function mint(name: string, choose: () => Promise<unknown> = async () => undefined) {
  await userEvent.click(screen.getByRole('button', { name: 'New credential' }));
  await userEvent.type(screen.getByLabelText('Name'), name);
  await choose();
  await userEvent.click(screen.getByRole('button', { name: 'Mint credential' }));
}

it('refuses a technician with the backend rule before asking the server', async () => {
  await openView({ role: 'technician' });
  expect(
    screen.getByText(
      'Only a scientist or admin of this workspace can mint, list or revoke agent credentials.'
    )
  ).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'New credential' })).toBeNull();
  expect(api.requests).toEqual([]);
});

it('shows the read failure and retries instead of claiming nothing was minted', async () => {
  api.on(
    'get',
    '/api/api-tokens',
    inTurn(new Response(null, { status: 503 }), { credentials: [live] })
  );
  await openView();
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
  api.on('get', '/api/api-tokens', refusal(403, { code: 'human_session_required' }));
  await openView();
  expect(
    await screen.findByText('Only a signed-in person can mint, list or revoke a credential.')
  ).toBeInTheDocument();
});

it('lists the fingerprint, reach, scopes, expiry, last use and revoked state', async () => {
  await openView();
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
  api.on('get', '/api/api-tokens', {
    credentials: [
      {
        ...live,
        status: 'suspended' as DelegatedCredentialSummary['status'],
        resource_mode: 'selected_studies' as DelegatedCredentialSummary['resource_mode'],
        scopes: ['data:read', 'toString' as DelegatedCredentialSummary['scopes'][number]],
      },
    ],
  });

  await openView();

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
  api.on('get', '/api/api-tokens', {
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

  await openView();

  await screen.findByRole('row', { name: /Suspended agent/ });
  expect(screen.getByRole('button', { name: 'New credential' })).toBeDisabled();
});

it('shows a minted secret once, then discards it with no way back', async () => {
  const user = userEvent.setup();
  const secret = `fp_${'a'.repeat(43)}`;
  api.on('post', '/api/api-tokens', {
    credential: { ...live, name: 'Fresh agent' },
    secret,
    secret_available: true,
  });
  const { queryClient: client } = await openView();
  await screen.findByRole('row', { name: /Nightly reporter/ });

  await mint('Fresh agent');

  expect(await screen.findByText('You will not see this again')).toBeInTheDocument();
  expect(screen.getByLabelText('Secret')).toHaveValue(secret);
  expect(mints()[0].body).toEqual({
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
  api.on('post', '/api/api-tokens', {
    credential: { ...live, name: 'Replayed agent' },
    secret: null,
    secret_available: false,
  });
  await openView();
  await screen.findByRole('row', { name: /Nightly reporter/ });

  await mint('Replayed agent');

  expect(await screen.findByText('This request had already been answered')).toBeInTheDocument();
  expect(screen.queryByLabelText('Secret')).toBeNull();
  expect(mints()[0].headers.get('Idempotency-Key')).toMatch(/^ui-[0-9a-f-]{36}$/);
});

it('refuses the experiment draft scope under a ceiling below scientist', async () => {
  const user = userEvent.setup();
  await openView();
  await screen.findByRole('row', { name: /Nightly reporter/ });

  await mint('Drafting agent', async () => {
    await user.click(screen.getByLabelText('Draft planned experiments'));
    await user.selectOptions(screen.getByLabelText('Role ceiling'), 'technician');
  });

  expect(
    await screen.findByText('The experiment draft scope needs a scientist ceiling.')
  ).toBeInTheDocument();
  expect(mints()).toEqual([]);
});

it('refuses a fixed-run credential with no runs chosen before it reaches the server', async () => {
  const user = userEvent.setup();
  await openView();
  await screen.findByRole('row', { name: /Nightly reporter/ });

  await mint('Bounded agent', async () => {
    await user.selectOptions(screen.getByLabelText('Reach'), 'runs');
  });

  expect(await screen.findByText('Choose 1 to 12 distinct runs.')).toBeInTheDocument();
  expect(mints()).toEqual([]);
});

it('revokes only after the confirmation is accepted', async () => {
  const user = userEvent.setup();
  api.on('post', '/api/api-tokens/{token_id}/revoke', { ...live, status: 'revoked' });
  await openView();
  await screen.findByRole('row', { name: /Nightly reporter/ });

  await user.click(screen.getByRole('button', { name: 'Revoke Nightly reporter' }));
  await user.click(await screen.findByRole('button', { name: 'Keep it' }));
  const revokes = () => api.requestsTo('post', '/api/api-tokens/{token_id}/revoke');
  expect(revokes()).toEqual([]);

  await user.click(screen.getByRole('button', { name: 'Revoke Nightly reporter' }));
  await user.click(await screen.findByRole('button', { name: 'Revoke' }));
  await waitFor(() => expect(revokes()).toHaveLength(1));
  expect(revokes()[0].pathParams).toEqual({ token_id: live.id });
});

it('names the server message when the workspace is already at its ceiling', async () => {
  api.on('post', '/api/api-tokens', refusal(409, { code: 'delegated_credential_limit_reached' }));
  await openView();
  await screen.findByRole('row', { name: /Nightly reporter/ });

  await mint('One too many');

  expect(
    await screen.findByText(/already holds the maximum of 20 active credentials/)
  ).toBeInTheDocument();
});

it('clears the failed attempt when opening a new create dialog', async () => {
  const user = userEvent.setup();
  api.on('post', '/api/api-tokens', refusal(429, 'Too Many Requests'));
  await openView();
  await mint('Attempt');
  expect(
    await screen.findByText('Too many requests. Wait before trying again.')
  ).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Cancel' }));
  await user.click(screen.getByRole('button', { name: 'New credential' }));
  expect(screen.queryByText('Too many requests. Wait before trying again.')).toBeNull();
  expect(screen.getByLabelText('Name')).toHaveValue('');
});

it('tells the holder to inspect the list after an unreadable create response', async () => {
  api.on('post', '/api/api-tokens', {
    credential: live,
    secret: null,
    secret_available: true,
  });
  await openView();
  await mint('Attempt');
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
  api.on('post', '/api/api-tokens', {
    credential: live,
    secret,
    secret_available: true,
  });
  await openView();
  await mint('Attempt');
  await user.click(await screen.findByRole('button', { name: 'Copy' }));
  expect(
    await screen.findByText('Copy failed — select the field and copy it by hand.')
  ).toBeInTheDocument();
  expect(screen.getByLabelText('Secret')).toHaveValue(secret);
});

it('pages fixed runs, names checkboxes, and never reuses another workspace page', async () => {
  const user = userEvent.setup();
  const run = runListItemFixture({ id: dead.run_ids[0], name: 'Run 51' });
  const firstPage = Array.from({ length: 50 }, (_, index) => ({
    ...run,
    id: `00000000-0000-4000-8000-${String(index + 1).padStart(12, '0')}`,
    name: `Run ${index + 1}`,
  }));
  api.on('get', '/api/runs', ({ query }) =>
    query.get('offset') === '50' ? runPage([run], 51, 50) : runPage(firstPage, 51)
  );
  let scopeKey = 'person:workspace';
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: 300000 } },
  });
  const view = await renderApp(<AgentCredentialsView />, {
    auth: () => ({ ...signedInAs, scopeKey }),
    queryClient,
  });
  await user.click(screen.getByRole('button', { name: 'New credential' }));
  expect(screen.getByRole('checkbox', { name: 'Read runs and measurements' })).toBeChecked();
  await user.selectOptions(screen.getByLabelText('Reach'), 'runs');
  await screen.findByText('Page 1 of 2');
  await user.click(screen.getByRole('button', { name: 'Next runs' }));
  await user.click(await screen.findByRole('checkbox', { name: 'Run 51' }));
  expect(screen.getByRole('checkbox', { name: 'Run 51' })).toBeChecked();
  expect(Object.fromEntries(runReads().at(-1)?.query ?? [])).toEqual({ limit: '50', offset: '50' });
  await user.click(screen.getByRole('button', { name: 'Cancel' }));
  scopeKey = 'person:second-workspace';
  api.on('get', '/api/runs', runPage([], 0));
  view.rerender(<AgentCredentialsView />);
  await user.click(screen.getByRole('button', { name: 'New credential' }));
  await user.selectOptions(screen.getByLabelText('Reach'), 'runs');
  expect(await screen.findByText('This workspace holds no runs yet.')).toBeInTheDocument();
  expect(screen.queryByRole('checkbox', { name: 'Run 51' })).toBeNull();
});

it('shows a read failure instead of claiming the workspace has no runs', async () => {
  const user = userEvent.setup();
  api.on(
    'get',
    '/api/runs',
    inTurn(new Response(null, { status: 503 }), runPage([runListItemFixture()], 1))
  );
  await openView();
  await user.click(screen.getByRole('button', { name: 'New credential' }));
  await user.selectOptions(screen.getByLabelText('Reach'), 'runs');
  expect(
    await screen.findByText('The server is unavailable. Try again shortly.')
  ).toBeInTheDocument();
  expect(screen.queryByText('This workspace holds no runs yet.')).toBeNull();

  await user.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('checkbox', { name: 'Run A' })).toBeInTheDocument();
});

it('keeps run requests closed during a workspace switch', async () => {
  const user = userEvent.setup();
  await openView({ isSwitching: true });
  await user.click(screen.getByRole('button', { name: 'New credential' }));
  await user.selectOptions(screen.getByLabelText('Reach'), 'runs');
  expect(screen.getByText('Loading runs…')).toBeInTheDocument();
  expect(runReads()).toEqual([]);
});

it('hides export:read from a non-admin scientist and offers it off-by-default to a workspace admin', async () => {
  const user = userEvent.setup();
  const secret = `fp_${'b'.repeat(43)}`;
  api.on('post', '/api/api-tokens', {
    credential: { ...live, name: 'Export agent', scopes: ['data:read', 'export:read'] },
    secret,
    secret_available: true,
  });

  const scientistView = await openView();
  await screen.findByRole('row', { name: /Nightly reporter/ });
  await user.click(screen.getByRole('button', { name: 'New credential' }));
  expect(screen.queryByLabelText('Export scientific bundles')).toBeNull();
  scientistView.unmount();

  await openView({ role: 'admin' });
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
  expect(mints()[0].body).toEqual({
    name: 'Export agent',
    scopes: ['data:read', 'export:read'],
    role_ceiling: 'scientist',
    resource_mode: 'workspace',
    run_ids: [],
    expires_in_days: 30,
  });
});

it('renders export:read label on listed credentials', async () => {
  api.on('get', '/api/api-tokens', {
    credentials: [{ ...live, scopes: ['export:read'] }],
  });
  await openView();
  const row = await screen.findByRole('row', { name: /Nightly reporter/ });
  expect(row).toHaveTextContent('Export scientific bundles');
});

it('replaces all permissions with a workspace-bound folder token', async () => {
  const secret = `fp_${'b'.repeat(43)}`;
  api.on('post', '/api/api-tokens', {
    credential: {
      ...live,
      name: 'Controller',
      scopes: ['files:stage'],
      role_ceiling: 'technician',
    },
    secret,
    secret_available: true,
  });
  await openView();
  await mint('Controller', () => userEvent.click(screen.getByLabelText('Folder upload only')));
  expect(await screen.findByLabelText('Secret')).toHaveValue(`${live.workspace_id}.${secret}`);
  expect(mints()[0].body).toMatchObject({
    scopes: ['files:stage'],
    role_ceiling: 'technician',
    resource_mode: 'workspace',
    run_ids: [],
  });
});
