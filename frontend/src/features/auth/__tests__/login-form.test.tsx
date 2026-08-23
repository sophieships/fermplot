import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { authAPI } from '@/lib/api/endpoints/auth';
import { APIError, ValidationError } from '@/lib/api/errors';
import type { Principal } from '@/lib/validation/auth.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { LoginForm } from '../components/login-form';

vi.mock('@/lib/api/endpoints/auth', () => ({
  authAPI: { login: vi.fn() },
}));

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

  it('honours a same-origin ?next= after sign-in', async () => {
    navigation.search = 'next=%2Fruns%2Fabc%3Ftab%3Ddata';
    vi.mocked(authAPI.login).mockResolvedValue(principal);
    render(<LoginForm />);

    await fillAndSubmit();

    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/runs/abc?tab=data'));
  });

  it('falls back to /runs for an external ?next=', async () => {
    navigation.search = 'next=https%3A%2F%2Fevil.example';
    vi.mocked(authAPI.login).mockResolvedValue(principal);
    render(<LoginForm />);

    await fillAndSubmit();

    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/runs'));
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
