import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiFetchStub } from '@/__tests__/fetch-stub';
import { apiClient } from '@/lib/api/client';
import { setAuthMode } from '@/lib/auth-mode';
import {
  admin,
  adminId,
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
  signedOut,
  text,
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

    it('gives two workspaces where the user has the same role separate storage scopes', async () => {
      answerMe(admin(), admin({ active_workspace: company }));
      await renderProvider();
      await waitFor(() => expect(text('scope')).toBe(`${adminId}:${sandbox.id}`));

      await userEvent.click(screen.getByRole('button', { name: 'Select company' }));

      await waitFor(() => expect(text('scope')).toBe(`${adminId}:${company.id}`));
      expect(sandbox.role).toBe(company.role);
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
  });

  describe('development personas', () => {
    beforeEach(() => setAuthMode('disabled'));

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
