import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiFetchStub } from '@/__tests__/fetch-stub';
import { apiClient } from '@/lib/api/client';
import { setAuthMode } from '@/lib/auth-mode';
import {
  admin,
  answerMe,
  cleanUpAuthHarness,
  company,
  failure,
  flush,
  meRequests,
  noAnswer,
  outsiderId,
  renderProvider,
  resetAuthHarness,
  sandbox,
  scientist,
  signedOut,
  text,
  unreachable,
} from './auth-provider-harness';

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

let api: ApiFetchStub;

describe('AuthProvider transitions', () => {
  beforeEach(() => {
    api = resetAuthHarness();
  });

  afterEach(cleanUpAuthHarness);

  describe('workspace selection', () => {
    it('refuses an answer for a workspace other than the one selected', async () => {
      answerMe(admin(), admin({ active_workspace: sandbox }));
      const user = userEvent.setup();
      await renderProvider();
      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));

      await user.click(screen.getByRole('button', { name: 'Select company' }));

      await waitFor(() =>
        expect(text('error')).toBe('Workspace validation returned an inconsistent principal')
      );
      expect(text('outcome')).toBe('Workspace validation returned an inconsistent principal');
      expect(text('switching')).toBe('idle');
    });

    it('ignores a selection without a session', async () => {
      answerMe(signedOut());
      const user = userEvent.setup();
      await renderProvider({ url: '/login' });
      await waitFor(() => expect(text('workspace')).toBe('none'));

      await user.click(screen.getByRole('button', { name: 'Select company' }));

      await waitFor(() => expect(text('outcome')).toBe('done'));
      expect(meRequests()).toHaveLength(1);
    });

    it('ignores a second selection, a retry and a recovery while one is pending', async () => {
      answerMe(admin(), noAnswer);
      const user = userEvent.setup();
      await renderProvider();
      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));
      await user.click(screen.getByRole('button', { name: 'Select company' }));
      await waitFor(() => expect(meRequests()).toHaveLength(2));

      await user.click(screen.getByRole('button', { name: 'Select company' }));
      await user.click(screen.getByRole('button', { name: 'Retry' }));
      await user.click(screen.getByRole('button', { name: 'Recover' }));
      await flush();

      expect(meRequests()).toHaveLength(2);
      expect(text('switching')).toBe('switching');
    });

    it('keeps a pending selection locked when sign-in happens meanwhile', async () => {
      answerMe(admin(), noAnswer);
      const user = userEvent.setup();
      await renderProvider();
      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));
      await user.click(screen.getByRole('button', { name: 'Select company' }));
      await waitFor(() => expect(meRequests()).toHaveLength(2));

      await user.click(screen.getByRole('button', { name: 'Sign in' }));
      await user.click(screen.getByRole('button', { name: 'Select company' }));
      await flush();

      expect(meRequests()).toHaveLength(2);
    });

    it('cancels requests still running for the previous workspace', async () => {
      api.on('get', '/api/runs', noAnswer);
      answerMe(admin(), admin({ active_workspace: company }));
      const user = userEvent.setup();
      await renderProvider();
      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));
      let oldRequest = 'pending';
      void apiClient.get('/runs').then(
        () => {
          oldRequest = 'resolved';
        },
        () => {
          oldRequest = 'rejected';
        }
      );

      await user.click(screen.getByRole('button', { name: 'Select company' }));

      await waitFor(() => expect(text('workspace')).toBe('Company'));
      await waitFor(() => expect(oldRequest).toBe('rejected'));
      expect(api.lastRequest('get', '/api/runs').signal?.aborted).toBe(true);
    });
  });

  describe('lost workspace recovery', () => {
    it('ignores recovery without a session', async () => {
      answerMe(signedOut());
      const user = userEvent.setup();
      await renderProvider({ url: '/login' });
      await waitFor(() => expect(text('workspace')).toBe('none'));

      await user.click(screen.getByRole('button', { name: 'Recover' }));

      await waitFor(() => expect(text('outcome')).toBe('done'));
      expect(meRequests()).toHaveLength(1);
    });

    it('signs the browser out of the app when recovery finds the session gone', async () => {
      answerMe(admin(), signedOut());
      const user = userEvent.setup();
      const { router } = await renderProvider({ url: '/runs' });
      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));

      await user.click(screen.getByRole('button', { name: 'Recover' }));

      await waitFor(() => expect(text('name')).toBe('anonymous'));
      await waitFor(() => expect(router.state.location.href).toBe('/login'));
      expect(router.history.length).toBe(1);
      expect(text('error')).toBe('no error');
      expect(text('switching')).toBe('idle');
    });

    it('clears the session without navigating outside jwt mode', async () => {
      setAuthMode('disabled');
      answerMe(admin(), signedOut());
      const user = userEvent.setup();
      const { router } = await renderProvider({ url: '/runs' });
      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));

      await user.click(screen.getByRole('button', { name: 'Recover' }));

      await waitFor(() => expect(text('name')).toBe('anonymous'));
      expect(router.state.location.href).toBe('/runs');
    });

    it('keeps the session and shows a server failure during recovery', async () => {
      answerMe(admin(), failure(503, 'Service unavailable'));
      vi.spyOn(console, 'warn').mockImplementation(() => undefined);
      const user = userEvent.setup();
      const { router } = await renderProvider({ url: '/runs' });
      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));

      await user.click(screen.getByRole('button', { name: 'Recover' }));

      await waitFor(() => expect(text('error')).toBe('API Error: 503 Service unavailable'));
      expect(text('name')).toBe('Administrator');
      expect(text('switching')).toBe('idle');
      expect(router.state.location.href).toBe('/runs');
    });

    it('allows a new selection after a failed recovery', async () => {
      answerMe(admin(), unreachable, admin({ active_workspace: company }));
      vi.spyOn(console, 'warn').mockImplementation(() => undefined);
      const user = userEvent.setup();
      await renderProvider();
      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));
      await user.click(screen.getByRole('button', { name: 'Recover' }));
      await waitFor(() => expect(text('error')).toBe('Network request failed'));

      await user.click(screen.getByRole('button', { name: 'Select company' }));

      await waitFor(() => expect(text('workspace')).toBe('Company'));
    });
  });

  describe('sign-out', () => {
    it('navigates to sign-in when signing out without a session', async () => {
      answerMe(signedOut());
      api.on('post', '/api/auth/logout', new Response(null, { status: 204 }));
      const user = userEvent.setup();
      const { router } = await renderProvider({ url: '/runs' });
      await waitFor(() => expect(router.state.location.href).toBe('/login?next=%2Fruns'));

      await user.click(screen.getByRole('button', { name: 'Sign out' }));

      await waitFor(() => expect(text('outcome')).toBe('done'));
      await waitFor(() => expect(router.state.location.href).toBe('/login'));
      expect(router.history.length).toBe(1);
    });
  });

  describe('development personas', () => {
    beforeEach(() => setAuthMode('disabled'));

    it('refuses persona selection when it is disabled', async () => {
      setAuthMode('jwt');
      answerMe(admin());
      const user = userEvent.setup();
      await renderProvider();
      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));

      await user.click(screen.getByRole('button', { name: 'Select scientist' }));

      await waitFor(() =>
        expect(text('outcome')).toBe('Development persona selection is disabled')
      );
      expect(meRequests()).toHaveLength(1);
      expect(text('persona')).toBe('no persona');
    });

    it('does nothing when the selected persona is already active', async () => {
      answerMe(scientist());
      const user = userEvent.setup();
      await renderProvider();
      await waitFor(() => expect(text('workspace')).toBe('Company'));

      await user.click(screen.getByRole('button', { name: 'Select scientist' }));

      await waitFor(() => expect(text('outcome')).toBe('done'));
      expect(meRequests()).toHaveLength(1);
      expect(document.cookie).not.toContain('fermplot_dev_persona=company-scientist');
    });

    it('refuses an answer for another persona and keeps the cookie it set', async () => {
      answerMe(admin({ id: outsiderId, display_name: 'Outsider' }), admin());
      const user = userEvent.setup();
      await renderProvider();
      await waitFor(() => expect(text('name')).toBe('Outsider'));

      await user.click(screen.getByRole('button', { name: 'Select scientist' }));

      await waitFor(() =>
        expect(text('error')).toBe('Persona validation returned an inconsistent principal')
      );
      expect(text('name')).toBe('Outsider');
      expect(document.cookie).toContain('fermplot_dev_persona=company-scientist');
    });
  });
});
