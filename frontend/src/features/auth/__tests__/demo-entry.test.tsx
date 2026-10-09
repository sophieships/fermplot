import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { authAPI } from '@/lib/api/endpoints/auth';
import { APIError } from '@/lib/api/errors';
import type { Principal } from '@/lib/validation/auth.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { DemoEntry } from '../components/demo-entry';

vi.mock('@/lib/api/endpoints/auth', () => ({
  authAPI: { startDemo: vi.fn() },
}));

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
  email: 'demo@fermplot.com',
  platform_roles: [],
  workspaces: [],
  active_workspace: null,
  catalogue_stale: false,
  context_required: false,
  demo: true,
  example_workspace_id: null,
};

const signIn = vi.fn();

describe('DemoEntry', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(useCurrentUser).mockReturnValue({
      signIn,
    } as unknown as ReturnType<typeof useCurrentUser>);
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
