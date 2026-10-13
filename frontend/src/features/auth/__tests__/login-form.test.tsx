import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { authAPI } from '@/lib/api/endpoints/auth';
import { APIError, ValidationError } from '@/lib/api/errors';
import type { Principal } from '@/lib/validation/auth.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { LoginForm } from '../components/login-form';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

vi.mock('@/lib/api/endpoints/auth', () => ({
  authAPI: { login: vi.fn(), demoAvailability: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/auth')>);

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: vi.fn(),
}));

const navigation = vi.hoisted(() => ({
  search: '',
  replace: vi.fn(),
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: navigation.replace }),
  useSearchParams: () => new URLSearchParams(navigation.search),
}));

const principal: Principal = {
  id: '00000000-0000-0000-0000-000000000200',
  display_name: 'Ada',
  principal_type: 'user',
  roles: [],
  email: 'ada@example.com',
  platform_roles: [],
  workspaces: [],
  active_workspace: null,
  catalogue_stale: false,
  demo: false,
  example_workspace_id: null,
  context_required: false,
};

const signIn = vi.fn();

async function fillAndSubmit(email = 'ada@example.com', password = 'correct horse') {
  await userEvent.type(screen.getByLabelText('Email'), email);
  await userEvent.type(screen.getByLabelText('Password'), password);
  await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
}

describe('LoginForm', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    navigation.search = '';
    vi.mocked(authAPI.demoAvailability).mockResolvedValue({ available: false });
    vi.mocked(useCurrentUser).mockReturnValue({
      signIn,
      isAuthenticated: false,
    } as unknown as ReturnType<typeof useCurrentUser>);
  });

  afterEach(() => {
    cleanup();
  });

  it('submits the credentials, seeds the provider and goes to /runs', async () => {
    vi.mocked(authAPI.login).mockResolvedValue(principal);
    render(<LoginForm />);

    await fillAndSubmit();

    expect(authAPI.login).toHaveBeenCalledWith({
      email: 'ada@example.com',
      password: 'correct horse',
    });
    expect(signIn).toHaveBeenCalledWith(principal);
    expect(navigation.replace).toHaveBeenCalledWith('/runs');
  });

  it('offers the demo only when the server says it is available', async () => {
    vi.mocked(authAPI.demoAvailability).mockResolvedValue({ available: true });
    render(<LoginForm />);

    expect(await screen.findByRole('link', { name: 'Try the demo' })).toHaveAttribute(
      'href',
      '/demo'
    );
  });

  it.each([
    ['unavailable', () => Promise.resolve({ available: false })],
    ['unreachable', () => Promise.reject(new APIError(503, 'Service Unavailable'))],
  ])('hides the demo when the server reports it %s', async (_case, answer) => {
    vi.mocked(authAPI.demoAvailability).mockImplementation(answer);
    render(<LoginForm />);

    await waitFor(() => expect(authAPI.demoAvailability).toHaveBeenCalled());
    await Promise.resolve();
    expect(screen.queryByRole('link', { name: 'Try the demo' })).not.toBeInTheDocument();
  });

  it('shows one generic message on 401 and keeps the field values', async () => {
    vi.mocked(authAPI.login).mockRejectedValue(new APIError(401, 'Unauthorized'));
    render(<LoginForm />);

    await fillAndSubmit('ada@example.com', 'wrong');

    expect(await screen.findByRole('alert')).toHaveTextContent('Email or password is incorrect.');
    expect(screen.getByLabelText('Email')).toHaveValue('ada@example.com');
    expect(screen.getByLabelText('Password')).toHaveValue('wrong');
    expect(signIn).not.toHaveBeenCalled();
    expect(navigation.replace).not.toHaveBeenCalled();
  });

  it('shows a distinct message on 429', async () => {
    vi.mocked(authAPI.login).mockRejectedValue(new APIError(429, 'Too Many Requests'));
    render(<LoginForm />);

    await fillAndSubmit();

    expect(await screen.findByRole('alert')).toHaveTextContent(/too many sign-in attempts/i);
  });

  it('reports an invalid email without calling the server', async () => {
    vi.mocked(authAPI.login).mockImplementation(() => {
      throw new ValidationError('Request validation failed', null);
    });
    render(<LoginForm />);

    await fillAndSubmit('not-an-email', 'whatever');

    expect(await screen.findByRole('alert')).toHaveTextContent('Enter a valid email address.');
  });

  it.each([
    ['same-origin', 'next=%2Fruns%2Fabc%3Ftab%3Ddata', '/runs/abc?tab=data'],
    ['external', 'next=https%3A%2F%2Fevil.example', '/runs'],
  ])('resolves the %s ?next= after sign-in', async (_case, search, destination) => {
    navigation.search = search;
    vi.mocked(authAPI.login).mockResolvedValue(principal);
    render(<LoginForm />);

    await fillAndSubmit();

    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith(destination));
  });

  it('sends an already-signed-in visitor on to next', async () => {
    navigation.search = 'next=%2Fanalytics';
    vi.mocked(useCurrentUser).mockReturnValue({
      signIn,
      isAuthenticated: true,
    } as unknown as ReturnType<typeof useCurrentUser>);
    render(<LoginForm />);

    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/analytics'));
    expect(authAPI.login).not.toHaveBeenCalled();
  });

  it('binds labels to inputs and links to the access request form', () => {
    render(<LoginForm />);

    expect(screen.getByLabelText('Email')).toHaveAttribute('type', 'email');
    expect(screen.getByLabelText('Password')).toHaveAttribute('type', 'password');
    expect(screen.getByRole('link', { name: 'Request access' })).toHaveAttribute(
      'href',
      '/request-access'
    );
    expect(screen.getByRole('link', { name: 'Forgot password?' })).toHaveAttribute(
      'href',
      '/forgot-password'
    );
  });
});
