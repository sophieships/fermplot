import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { signIn, submitPasswords } from '@/__tests__/auth-form';
import { inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { principalFixture } from '@/__tests__/fixtures/principal';
import { renderAt } from '@/__tests__/memory-router';
import { AcceptInviteForm } from '../components/accept-invite-form';
import { INVALID_RESET_MESSAGE, ResetPasswordForm } from '../components/reset-password-form';

const STRONG = 'a-perfectly-long-password';

let api: ReturnType<typeof stubApiFetch>;

afterEach(() => vi.restoreAllMocks());

beforeEach(() => {
  signIn.mockReset();
  api = stubApiFetch();
});

describe('AcceptInviteForm', () => {
  const principal = principalFixture({
    display_name: 'New Person',
    roles: ['admin'],
    email: 'new@example.com',
  });
  const setPasswords = (password: string, confirm = password) =>
    submitPasswords('Set password and sign in', password, confirm);
  const open = (url = '/invite/accept?token=abc.def') =>
    renderAt(url, <AcceptInviteForm />, { auth: { signIn } });

  beforeEach(() => {
    api.on('get', '/api/auth/invite', { email: 'new@example.com', display_name: 'New Person' });
  });

  it('previews the invite, sets the password, seeds the provider and goes to /runs', async () => {
    api.on('post', '/api/auth/accept-invite', principal);
    const replace = vi.spyOn(window.location, 'replace').mockImplementation(() => {});
    await open();

    expect(await screen.findByText('Welcome, New Person')).toBeInTheDocument();
    expect(api.lastRequest('get', '/api/auth/invite').query.get('token')).toBe('abc.def');
    expect(screen.getByLabelText('Email')).toHaveValue('new@example.com');

    await setPasswords(STRONG);

    await waitFor(() => expect(replace).toHaveBeenCalledWith('/runs'));
    expect(api.lastRequest('post', '/api/auth/accept-invite').body).toEqual({
      token: 'abc.def',
      password: STRONG,
    });
    expect(signIn).toHaveBeenCalledWith(principal);
  });

  it('shows both recovery paths for a 400 preview', async () => {
    api.on('get', '/api/auth/invite', refusal(400, 'Bad Request'));
    await open();

    expect(await screen.findByText(/removed during the beta/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Email me a new sign-in link' })).toHaveAttribute(
      'href',
      '/forgot-password'
    );
    expect(screen.getByRole('link', { name: 'Request access again' })).toHaveAttribute(
      'href',
      '/request-access'
    );
  });

  it('treats a missing token as invalid without calling the server', async () => {
    await open('/invite/accept');

    expect(await screen.findByText(/removed during the beta/)).toBeInTheDocument();
    expect(api.requests).toEqual([]);
  });

  it('refuses a short or mismatched password before submitting', async () => {
    await open();
    await screen.findByText('Welcome, New Person');

    await setPasswords('short');
    expect(await screen.findByRole('alert')).toHaveTextContent(/at least 12 characters/i);

    await userEvent.clear(screen.getByLabelText('Password'));
    await userEvent.clear(screen.getByLabelText('Confirm password'));
    await setPasswords(STRONG, `${STRONG}-typo`);
    expect(await screen.findByRole('alert')).toHaveTextContent(/do not match/i);

    expect(api.requestsTo('post', '/api/auth/accept-invite')).toEqual([]);
  });

  it('shows the backend policy message on a 422', async () => {
    api.on(
      'post',
      '/api/auth/accept-invite',
      refusal(422, { code: 'password_policy', message: 'Password is too common.' })
    );
    await open();
    await screen.findByText('Welcome, New Person');

    await setPasswords(STRONG);

    expect(await screen.findByRole('alert')).toHaveTextContent('Password is too common.');
    expect(signIn).not.toHaveBeenCalled();
  });

  it('switches to the invalid state when acceptance answers 400', async () => {
    api.on('post', '/api/auth/accept-invite', refusal(400, 'Bad Request'));
    await open();
    await screen.findByText('Welcome, New Person');

    await setPasswords(STRONG);

    expect(await screen.findByText(/removed during the beta/)).toBeInTheDocument();
    expect(signIn).not.toHaveBeenCalled();
  });
});

describe('ResetPasswordForm', () => {
  const principal = principalFixture();
  const preview = { email: 'ada@example.com', display_name: 'Ada' };
  const open = () =>
    renderAt('/reset-password?token=abc.def', <ResetPasswordForm />, { auth: { signIn } });

  it('previews the link, sets the password, seeds the provider and goes to /runs', async () => {
    api.on('get', '/api/auth/password-reset', preview);
    api.on('post', '/api/auth/password-reset', principal);
    const replace = vi.spyOn(window.location, 'replace').mockImplementation(() => {});
    await open();

    expect(await screen.findByText('Choose a new password, Ada')).toBeInTheDocument();
    expect(api.lastRequest('get', '/api/auth/password-reset').query.get('token')).toBe('abc.def');
    expect(screen.getByLabelText('Email')).toHaveValue('ada@example.com');

    await submitPasswords('Set new password and sign in', STRONG);

    await waitFor(() => expect(replace).toHaveBeenCalledWith('/runs'));
    expect(api.lastRequest('post', '/api/auth/password-reset').body).toEqual({
      token: 'abc.def',
      password: STRONG,
    });
    expect(signIn).toHaveBeenCalledWith(principal);
  });

  it('shows the invalid state for a 400 preview with a way to ask for a new link', async () => {
    api.on('get', '/api/auth/password-reset', refusal(400, 'Bad Request'));
    await open();

    expect(await screen.findByText(INVALID_RESET_MESSAGE)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Request a new link' })).toHaveAttribute(
      'href',
      '/forgot-password'
    );
    expect(screen.getByRole('link', { name: 'Back to sign in' })).toHaveAttribute('href', '/login');
  });

  it('checks the link again from the unavailable state and then shows the form', async () => {
    api.on('get', '/api/auth/password-reset', inTurn(refusal(503, 'Service Unavailable'), preview));
    await open();

    await userEvent.click(await screen.findByRole('button', { name: 'Try again' }));

    expect(await screen.findByText('Choose a new password, Ada')).toBeInTheDocument();
    expect(api.requestsTo('get', '/api/auth/password-reset')).toHaveLength(2);
  });

  it('offers sign-in when the server cannot be reached', async () => {
    api.on('get', '/api/auth/password-reset', () => Promise.reject(new TypeError('Load failed')));
    await open();

    expect(await screen.findByRole('link', { name: 'Back to sign in' })).toHaveAttribute(
      'href',
      '/login'
    );
  });
});
