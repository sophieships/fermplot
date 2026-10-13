import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { authAPI } from '@/lib/api/endpoints/auth';
import { APIError } from '@/lib/api/errors';
import type { Principal } from '@/lib/validation/auth.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { DemoEntry } from '../components/demo-entry';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

vi.mock('@/lib/api/endpoints/auth', () => ({
  authAPI: { startDemo: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/auth')>);

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: vi.fn(),
}));

const navigation = vi.hoisted(() => ({ replace: vi.fn() }));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: navigation.replace }),
}));

const principal: Principal = {
  id: '00000000-0000-0000-0000-000000000300',
  display_name: 'Demo visitor',
  principal_type: 'user',
  roles: [],
  email: null,
  platform_roles: [],
  workspaces: [],
  active_workspace: null,
  catalogue_stale: false,
  context_required: false,
  demo: true,
  example_workspace_id: null,
};

const signIn = vi.fn();

function signedIn(current: Principal | null, isLoading = false): void {
  vi.mocked(useCurrentUser).mockReturnValue({
    principal: current,
    isLoading,
    signIn,
  } as unknown as ReturnType<typeof useCurrentUser>);
}

describe('DemoEntry', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    signedIn(null);
  });

  afterEach(() => {
    cleanup();
  });

  it('starts the demo session and goes to the runs', async () => {
    vi.mocked(authAPI.startDemo).mockResolvedValue(principal);
    render(<DemoEntry />);

    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/runs'));
    expect(signIn).toHaveBeenCalledWith(principal);
    expect(authAPI.startDemo).toHaveBeenCalledTimes(1);
  });

  it('sends a signed-in user to the app without starting a demo session', async () => {
    signedIn({ ...principal, demo: false, email: 'scientist@fermplot.com' });
    render(<DemoEntry />);

    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/runs'));
    expect(authAPI.startDemo).not.toHaveBeenCalled();
    expect(signIn).not.toHaveBeenCalled();
  });

  it('waits for the current identity before starting the demo', async () => {
    vi.mocked(authAPI.startDemo).mockResolvedValue(principal);
    signedIn(null, true);
    const { rerender } = render(<DemoEntry />);
    expect(authAPI.startDemo).not.toHaveBeenCalled();

    signedIn(null);
    rerender(<DemoEntry />);

    await waitFor(() => expect(signIn).toHaveBeenCalledWith(principal));
    expect(authAPI.startDemo).toHaveBeenCalledTimes(1);
  });

  it('sends a user the server reports as signed in to the app', async () => {
    vi.mocked(authAPI.startDemo).mockRejectedValue(new APIError(409, 'Conflict'));
    render(<DemoEntry />);

    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/runs'));
    expect(signIn).not.toHaveBeenCalled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it.each([
    [404, 'Not Found'],
    [503, 'Service Unavailable'],
  ])('says the demo is unavailable on %i and links onward', async (status, text) => {
    vi.mocked(authAPI.startDemo).mockRejectedValue(new APIError(status, text));
    render(<DemoEntry />);

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The demo is not available right now'
    );
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login');
    expect(screen.getByRole('link', { name: 'Request access' })).toHaveAttribute(
      'href',
      '/request-access'
    );
    expect(signIn).not.toHaveBeenCalled();
    expect(navigation.replace).not.toHaveBeenCalled();
  });
});
