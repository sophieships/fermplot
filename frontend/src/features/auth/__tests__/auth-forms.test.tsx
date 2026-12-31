import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { signIn } from '@/__tests__/auth-form';
import { refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { principalFixture } from '@/__tests__/fixtures/principal';
import { renderAt } from '@/__tests__/memory-router';
import { setAuthMode } from '@/lib/auth-mode';
import { ForgotPasswordForm, RECEIVED_MESSAGE } from '../components/forgot-password-form';
import { LoginForm } from '../components/login-form';
import { RequestAccessForm } from '../components/request-access-form';

let api: ReturnType<typeof stubApiFetch>;

beforeEach(() => {
  signIn.mockReset();
  api = stubApiFetch();
});

describe('LoginForm', () => {
  const principal = principalFixture();
  const open = (url = '/login', isAuthenticated = false) =>
    renderAt(url, <LoginForm />, { auth: { signIn, isAuthenticated } });

  async function fillAndSubmit(email = 'ada@example.com', password = 'correct horse') {
    await userEvent.type(screen.getByLabelText('Email'), email);
    await userEvent.type(screen.getByLabelText('Password'), password);
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
  }

  beforeEach(() => api.on('get', '/api/auth/demo', { available: false }));

  it('warns about unsaved edits after a session expires', async () => {
    await open('/login?expired=1');
    expect(screen.getByRole('alert')).toHaveTextContent(/unsaved edits/i);
  });

  it('submits the credentials, seeds the provider and goes to /runs in place of sign-in', async () => {
    api.on('post', '/api/auth/login', principal);
    const { router } = await open();

    expect(screen.queryByRole('button', { name: /institution/ })).not.toBeInTheDocument();
    await fillAndSubmit();

    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
    expect(api.lastRequest('post', '/api/auth/login').body).toEqual({
      email: 'ada@example.com',
      password: 'correct horse',
    });
    expect(signIn).toHaveBeenCalledWith(principal);
    expect(router.history.length).toBe(1);
  });

  it('offers a same-site institutional sign-in and keeps the administrator fallback', async () => {
    setAuthMode('jwt', 'admin_password_only');
    await open('/login?oidc=failed');
    const button = screen.getByRole('button', { name: 'Sign in with your institution' });
    expect(button.closest('form')).toHaveAttribute('method', 'post');
    expect(button.closest('form')).toHaveAttribute('action', '/api/auth/oidc/start');
    expect(screen.getByRole('button', { name: 'Administrator sign-in' })).toBeEnabled();
    expect(screen.getByRole('alert')).toHaveTextContent('Institutional sign-in failed');
  });

  it('offers the demo when the server says it is available', async () => {
    api.on('get', '/api/auth/demo', { available: true });
    await open();

    expect(await screen.findByRole('link', { name: 'Try the demo' })).toHaveAttribute(
      'href',
      '/demo'
    );
  });

  it.each([
    ['unavailable', { available: false }],
    ['unreachable', refusal(503, 'Service Unavailable')],
  ])('hides the demo when the server reports it %s', async (_case, answer) => {
    api.on('get', '/api/auth/demo', answer);
    await open();

    await waitFor(() => expect(api.requestsTo('get', '/api/auth/demo')).toHaveLength(1));
    // Typing gives the settled answer time to draw a link.
    await userEvent.type(screen.getByLabelText('Email'), 'ada@example.com');
    expect(screen.queryByRole('link', { name: 'Try the demo' })).not.toBeInTheDocument();
  });

  it('shows one generic message on 401 and keeps the field values', async () => {
    api.on('post', '/api/auth/login', refusal(401, 'Unauthorized'));
    const { router } = await open();

    await fillAndSubmit('ada@example.com', 'wrong');

    expect(await screen.findByRole('alert')).toHaveTextContent('Email or password is incorrect.');
    expect(screen.getByLabelText('Email')).toHaveValue('ada@example.com');
    expect(screen.getByLabelText('Password')).toHaveValue('wrong');
    expect(signIn).not.toHaveBeenCalled();
    expect(router.state.location.href).toBe('/login');
  });

  it('shows a distinct message on 429', async () => {
    api.on('post', '/api/auth/login', refusal(429, 'Too Many Requests'));
    await open();

    await fillAndSubmit();

    expect(await screen.findByRole('alert')).toHaveTextContent(/too many sign-in attempts/i);
  });

  it('reports an invalid email without calling the server', async () => {
    await open();

    await fillAndSubmit('not-an-email', 'whatever');

    expect(await screen.findByRole('alert')).toHaveTextContent('Enter a valid email address.');
    expect(api.requestsTo('post', '/api/auth/login')).toEqual([]);
  });

  it.each([
    ['same-origin', 'next=%2Fruns%2Fabc%3Ftab%3Ddata', '/runs/abc?tab=data'],
    ['external', 'next=https%3A%2F%2Fevil.example', '/runs'],
  ])('resolves the %s ?next= after sign-in', async (_case, search, destination) => {
    api.on('post', '/api/auth/login', principal);
    const { router } = await open(`/login?${search}`);

    expect(screen.queryByRole('button', { name: /institution/ })).not.toBeInTheDocument();
    await fillAndSubmit();

    await waitFor(() => expect(router.state.location.href).toBe(destination));
  });

  it('sends an already-signed-in visitor on to next', async () => {
    const { router } = await open('/login?next=%2Fanalytics', true);

    await waitFor(() => expect(router.state.location.href).toBe('/analytics'));
    expect(api.requestsTo('post', '/api/auth/login')).toEqual([]);
  });

  it('binds labels to inputs and links to the access request form', async () => {
    await open();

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

describe('ForgotPasswordForm', () => {
  async function submit(email = 'ada@example.com') {
    await userEvent.type(screen.getByLabelText('Email'), email);
    await userEvent.click(screen.getByRole('button', { name: 'Send reset link' }));
  }

  it('submits the address and shows the one acknowledgement on a 202', async () => {
    api.on('post', '/api/auth/forgot-password', { status: 'received' });
    await renderAt('/', <ForgotPasswordForm />);

    await submit();

    expect(await screen.findByText(RECEIVED_MESSAGE)).toBeInTheDocument();
    expect(api.lastRequest('post', '/api/auth/forgot-password').body).toEqual({
      email: 'ada@example.com',
    });
    expect(screen.getByRole('link', { name: 'Back to sign in' })).toHaveAttribute('href', '/login');
  });

  it.each([
    [429, /too many attempts/i],
    [503, /not available right now/i],
  ])('explains a %i and acknowledges nothing', async (status, message) => {
    api.on('post', '/api/auth/forgot-password', refusal(status, 'refused'));
    await renderAt('/', <ForgotPasswordForm />);

    await submit();

    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(screen.queryByText(RECEIVED_MESSAGE)).not.toBeInTheDocument();
  });

  it('asks for a valid address without calling the server', async () => {
    await renderAt('/', <ForgotPasswordForm />);

    await submit('not-an-address');

    expect(await screen.findByRole('alert')).toHaveTextContent(/valid email/i);
    expect(api.requests).toEqual([]);
  });

  it('links back to sign in from the form', async () => {
    await renderAt('/', <ForgotPasswordForm />);

    expect(screen.getByLabelText('Email')).toHaveAttribute('type', 'email');
    expect(screen.getByRole('link', { name: 'Back to sign in' })).toHaveAttribute('href', '/login');
  });
});

describe('RequestAccessForm', () => {
  async function fill() {
    await userEvent.type(screen.getByLabelText('Name'), 'Ada Lovelace');
    await userEvent.type(screen.getByLabelText('Email'), 'ada@example.com');
    await userEvent.type(screen.getByLabelText(/Organization/), 'Acme Bio');
    await userEvent.type(screen.getByLabelText(/What do you want to test/), 'Comparisons');
  }
  const submit = () => userEvent.click(screen.getByRole('button', { name: 'Request access' }));

  it('posts the request and shows the received state', async () => {
    api.on('post', '/api/auth/request-access', { status: 'received' });
    await renderAt('/', <RequestAccessForm />);

    await fill();
    await submit();

    expect(await screen.findByText(/request received/i)).toBeInTheDocument();
    expect(api.lastRequest('post', '/api/auth/request-access').body).toEqual({
      email: 'ada@example.com',
      display_name: 'Ada Lovelace',
      organization: 'Acme Bio',
      reason: 'Comparisons',
    });
    expect(screen.getByText(/ada@example.com/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Back to sign in' })).toHaveAttribute('href', '/login');
  });

  it('sends null for the optional fields when they are blank', async () => {
    api.on('post', '/api/auth/request-access', { status: 'received' });
    await renderAt('/', <RequestAccessForm />);

    await userEvent.type(screen.getByLabelText('Name'), 'Ada');
    await userEvent.type(screen.getByLabelText('Email'), 'ada@example.com');
    await submit();

    await screen.findByText(/request received/i);
    expect(api.lastRequest('post', '/api/auth/request-access').body).toEqual({
      email: 'ada@example.com',
      display_name: 'Ada',
      organization: null,
      reason: null,
    });
  });

  it('shows a retry-later message on 429 and keeps the form', async () => {
    api.on('post', '/api/auth/request-access', refusal(429, 'Too Many Requests'));
    await renderAt('/', <RequestAccessForm />);

    await fill();
    await submit();

    expect(await screen.findByRole('alert')).toHaveTextContent(/wait a minute/i);
    expect(screen.getByLabelText('Email')).toHaveValue('ada@example.com');
  });
});
