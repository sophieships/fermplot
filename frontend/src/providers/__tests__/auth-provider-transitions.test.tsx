import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { apiClient } from '@/lib/api/client';
import { authAPI } from '@/lib/api/endpoints/auth';
import { APIError } from '@/lib/api/errors';
import { setAuthMode } from '@/lib/auth-mode';
import {
  admin,
  cleanUpAuthHarness,
  company,
  flush,
  outsiderId,
  pendingUntilAborted,
  renderProvider,
  resetAuthHarness,
  sandbox,
  scientist,
  text,
} from './auth-provider-harness';

vi.mock(
  '@/lib/api/endpoints/auth',
  () =>
    ({
      authAPI: {
        me: vi.fn(),
        logout: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/auth')>
);

let personaSelection = true;

vi.mock('@/lib/dev-auth', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/dev-auth')>()),
  devPersonaSelectionEnabled: () => personaSelection,
}));

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

describe('AuthProvider transitions', () => {
  beforeEach(() => {
    resetAuthHarness();
    personaSelection = true;
  });

  afterEach(cleanUpAuthHarness);

  describe('workspace selection', () => {
    it('refuses an answer for a workspace other than the one selected', async () => {
      vi.mocked(authAPI.me)
        .mockResolvedValueOnce(admin())
        .mockResolvedValueOnce(admin({ active_workspace: sandbox }));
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
      vi.mocked(authAPI.me).mockRejectedValue(new APIError(401, 'Unauthorized'));
      const user = userEvent.setup();
      await renderProvider({ url: '/login' });
      await waitFor(() => expect(text('workspace')).toBe('none'));

      await user.click(screen.getByRole('button', { name: 'Select company' }));

      await waitFor(() => expect(text('outcome')).toBe('done'));
      expect(authAPI.me).toHaveBeenCalledTimes(1);
    });

    it('ignores a second selection, a retry and a recovery while one is pending', async () => {
      vi.mocked(authAPI.me)
        .mockResolvedValueOnce(admin())
        .mockImplementation(pendingUntilAborted());
      const user = userEvent.setup();
      await renderProvider();
      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));
      await user.click(screen.getByRole('button', { name: 'Select company' }));
      await waitFor(() => expect(authAPI.me).toHaveBeenCalledTimes(2));

      await user.click(screen.getByRole('button', { name: 'Select company' }));
      await user.click(screen.getByRole('button', { name: 'Retry' }));
      await user.click(screen.getByRole('button', { name: 'Recover' }));
      await flush();

      expect(authAPI.me).toHaveBeenCalledTimes(2);
      expect(text('switching')).toBe('switching');
    });

    it('keeps a pending selection locked when sign-in happens meanwhile', async () => {
      vi.mocked(authAPI.me)
        .mockResolvedValueOnce(admin())
        .mockImplementation(pendingUntilAborted());
      const user = userEvent.setup();
      await renderProvider();
      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));
      await user.click(screen.getByRole('button', { name: 'Select company' }));
      await waitFor(() => expect(authAPI.me).toHaveBeenCalledTimes(2));

      await user.click(screen.getByRole('button', { name: 'Sign in' }));
      await user.click(screen.getByRole('button', { name: 'Select company' }));
      await flush();

      expect(authAPI.me).toHaveBeenCalledTimes(2);
    });

    it('cancels requests still running for the previous workspace', async () => {
      vi.stubGlobal(
        'fetch',
        vi.fn(
          (_url: string, init: RequestInit) =>
            new Promise((_resolve, reject) => {
              init.signal?.addEventListener('abort', () => reject(init.signal?.reason));
            })
        )
      );
      vi.mocked(authAPI.me)
        .mockResolvedValueOnce(admin())
        .mockResolvedValueOnce(admin({ active_workspace: company }));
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
    });
  });

  describe('lost workspace recovery', () => {
    it('ignores recovery without a session', async () => {
      vi.mocked(authAPI.me).mockRejectedValue(new APIError(401, 'Unauthorized'));
      const user = userEvent.setup();
      await renderProvider({ url: '/login' });
      await waitFor(() => expect(text('workspace')).toBe('none'));

      await user.click(screen.getByRole('button', { name: 'Recover' }));

      await waitFor(() => expect(text('outcome')).toBe('done'));
      expect(authAPI.me).toHaveBeenCalledTimes(1);
    });

    it('signs the browser out of the app when recovery finds the session gone', async () => {
      vi.mocked(authAPI.me)
        .mockResolvedValueOnce(admin())
        .mockRejectedValueOnce(new APIError(401, 'Unauthorized'));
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
      vi.mocked(authAPI.me)
        .mockResolvedValueOnce(admin())
        .mockRejectedValueOnce(new APIError(401, 'Unauthorized'));
      const user = userEvent.setup();
      const { router } = await renderProvider({ url: '/runs' });
      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));

      await user.click(screen.getByRole('button', { name: 'Recover' }));

      await waitFor(() => expect(text('name')).toBe('anonymous'));
      expect(router.state.location.href).toBe('/runs');
    });

    it('keeps the session and shows a server failure during recovery', async () => {
      vi.mocked(authAPI.me)
        .mockResolvedValueOnce(admin())
        .mockRejectedValueOnce(new APIError(503, 'Service unavailable'));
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
      vi.mocked(authAPI.me)
        .mockResolvedValueOnce(admin())
        .mockRejectedValueOnce(new Error('Identity unavailable'))
        .mockResolvedValueOnce(admin({ active_workspace: company }));
      vi.spyOn(console, 'warn').mockImplementation(() => undefined);
      const user = userEvent.setup();
      await renderProvider();
      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));
      await user.click(screen.getByRole('button', { name: 'Recover' }));
      await waitFor(() => expect(text('error')).toBe('Identity unavailable'));

      await user.click(screen.getByRole('button', { name: 'Select company' }));

      await waitFor(() => expect(text('workspace')).toBe('Company'));
    });
  });

  describe('sign-out', () => {
    it('navigates to sign-in when signing out without a session', async () => {
      vi.mocked(authAPI.me).mockRejectedValue(new APIError(401, 'Unauthorized'));
      vi.mocked(authAPI.logout).mockResolvedValue(null);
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
    it('refuses persona selection when it is disabled', async () => {
      personaSelection = false;
      vi.mocked(authAPI.me).mockResolvedValue(admin());
      const user = userEvent.setup();
      await renderProvider();
      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));

      await user.click(screen.getByRole('button', { name: 'Select scientist' }));

      await waitFor(() =>
        expect(text('outcome')).toBe('Development persona selection is disabled')
      );
      expect(authAPI.me).toHaveBeenCalledTimes(1);
      expect(text('persona')).toBe('no persona');
    });

    it('does nothing when the selected persona is already active', async () => {
      vi.mocked(authAPI.me).mockResolvedValue(scientist());
      const user = userEvent.setup();
      await renderProvider();
      await waitFor(() => expect(text('workspace')).toBe('Company'));

      await user.click(screen.getByRole('button', { name: 'Select scientist' }));

      await waitFor(() => expect(text('outcome')).toBe('done'));
      expect(authAPI.me).toHaveBeenCalledTimes(1);
      expect(document.cookie).not.toContain('fermplot_dev_persona=company-scientist');
    });

    it('refuses an answer for another persona and keeps the cookie it set', async () => {
      vi.mocked(authAPI.me)
        .mockResolvedValueOnce(admin({ id: outsiderId, display_name: 'Outsider' }))
        .mockResolvedValueOnce(admin());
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
