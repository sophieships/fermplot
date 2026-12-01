import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { NavUser } from '@/components/nav-user';
import { SidebarProvider } from '@/components/ui/sidebar';
import { apiClient } from '@/lib/api/client';
import { authAPI, type Principal } from '@/lib/api/endpoints/auth';
import { APIError } from '@/lib/api/errors';
import {
  admin,
  adminId,
  cleanUpAuthHarness,
  company,
  companyId,
  flush,
  pendingUntilAborted,
  rememberWorkspace,
  renderProvider,
  resetAuthHarness,
  sandbox,
  sandboxId,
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

vi.mock('@/lib/dev-auth', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/dev-auth')>()),
  devPersonaSelectionEnabled: () => true,
}));

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

describe('AuthProvider identity load', () => {
  beforeEach(() => {
    resetAuthHarness();
  });

  afterEach(cleanUpAuthHarness);

  describe('remembered workspace', () => {
    it('asks again without a workspace when the answer names another active workspace', async () => {
      rememberWorkspace(adminId, companyId);
      vi.mocked(authAPI.me)
        .mockResolvedValueOnce(admin({ active_workspace: sandbox }))
        .mockResolvedValueOnce(admin({ active_workspace: null, context_required: true }));

      await renderProvider();

      await waitFor(() => expect(text('workspace')).toBe('none'));
      expect(authAPI.me).toHaveBeenCalledTimes(2);
      expect(authAPI.me).toHaveBeenNthCalledWith(2, null, expect.any(Object));
      expect(localStorage.removeItem).toHaveBeenCalledWith(`fermplot.workspace.${adminId}`);
    });

    it('asks again when the active workspace is missing from the memberships', async () => {
      rememberWorkspace(adminId, companyId);
      vi.mocked(authAPI.me)
        .mockResolvedValueOnce(admin({ workspaces: [sandbox], active_workspace: company }))
        .mockResolvedValueOnce(admin({ workspaces: [sandbox], active_workspace: sandbox }));

      await renderProvider();

      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));
      expect(authAPI.me).toHaveBeenCalledTimes(2);
    });

    it('forgets a remembered workspace the server refuses with 422', async () => {
      rememberWorkspace(adminId, companyId);
      vi.mocked(authAPI.me)
        .mockRejectedValueOnce(new APIError(422, 'Unprocessable'))
        .mockResolvedValueOnce(admin());

      await renderProvider();

      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));
      expect(authAPI.me).toHaveBeenNthCalledWith(2, null, expect.any(Object));
      expect(localStorage.removeItem).toHaveBeenCalledWith(`fermplot.workspace.${adminId}`);
    });

    it('reports a server failure while checking the remembered workspace', async () => {
      rememberWorkspace(adminId, companyId);
      vi.spyOn(console, 'error').mockImplementation(() => undefined);
      vi.mocked(authAPI.me)
        .mockRejectedValueOnce(new APIError(503, 'Service unavailable'))
        .mockResolvedValue(admin());

      await renderProvider();

      await waitFor(() => expect(text('error')).toBe('API Error: 503 Service unavailable'));
      expect(authAPI.me).toHaveBeenCalledTimes(1);
      expect(text('name')).toBe('anonymous');
    });
  });

  describe('first sign-in workspace', () => {
    it('leaves a single owned workspace unselected when there is no example workspace', async () => {
      vi.mocked(authAPI.me).mockResolvedValue(
        admin({ workspaces: [sandbox], active_workspace: null, context_required: true })
      );

      await renderProvider();

      await waitFor(() => expect(text('name')).toBe('Administrator'));
      expect(text('workspace')).toBe('none');
      expect(apiClient.getActiveWorkspace()).toBeNull();
    });

    it('leaves a service principal without a selected workspace', async () => {
      vi.mocked(authAPI.me).mockResolvedValue(
        admin({
          principal_type: 'service',
          workspaces: [company, sandbox],
          example_workspace_id: companyId,
          active_workspace: null,
          context_required: true,
        })
      );

      await renderProvider();

      await waitFor(() => expect(text('name')).toBe('Administrator'));
      expect(text('workspace')).toBe('none');
      expect(apiClient.getActiveWorkspace()).toBeNull();
    });

    it('shows the workspace chooser for an unknown principal type', async () => {
      vi.mocked(authAPI.me).mockResolvedValue(
        admin({
          principal_type: 'automation' as Principal['principal_type'],
          workspaces: [company, sandbox],
          example_workspace_id: companyId,
          active_workspace: null,
          context_required: true,
        })
      );

      await renderProvider({
        children: (
          <SidebarProvider>
            <NavUser />
          </SidebarProvider>
        ),
      });

      expect(await screen.findByText('Choose a workspace')).toBeInTheDocument();
      expect(apiClient.getActiveWorkspace()).toBeNull();
    });
  });

  describe('identity load', () => {
    it('shows a non-401 API failure instead of redirecting to sign-in', async () => {
      vi.spyOn(console, 'error').mockImplementation(() => undefined);
      vi.mocked(authAPI.me).mockRejectedValue(new APIError(503, 'Service unavailable'));

      const { router } = await renderProvider({ url: '/runs' });

      await waitFor(() => expect(text('error')).toBe('API Error: 503 Service unavailable'));
      expect(router.state.location.href).toBe('/runs');
      expect(router.history.length).toBe(1);
    });

    it('logs each failed load with its attempt number', async () => {
      const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
      vi.mocked(authAPI.me).mockRejectedValue(new Error('Identity unavailable'));
      const user = userEvent.setup();
      await renderProvider();
      await waitFor(() => expect(text('error')).toBe('Identity unavailable'));
      expect(consoleError).toHaveBeenLastCalledWith(
        expect.any(String),
        expect.objectContaining({ context: expect.objectContaining({ attempt: 1 }) })
      );

      await user.click(screen.getByRole('button', { name: 'Retry' }));

      await waitFor(() => expect(authAPI.me).toHaveBeenCalledTimes(2));
      await waitFor(() =>
        expect(consoleError).toHaveBeenLastCalledWith(
          expect.any(String),
          expect.objectContaining({ context: expect.objectContaining({ attempt: 2 }) })
        )
      );
    });

    it('cancels a pending load and keeps loading when retried', async () => {
      const signals: AbortSignal[] = [];
      vi.mocked(authAPI.me).mockImplementation((workspaceId, config) => {
        if (config?.signal) signals.push(config.signal);
        return pendingUntilAborted()(workspaceId, config);
      });
      const user = userEvent.setup();
      await renderProvider();
      expect(text('workspace')).toBe('loading');

      await user.click(screen.getByRole('button', { name: 'Retry' }));

      await waitFor(() => expect(authAPI.me).toHaveBeenCalledTimes(2));
      await flush();
      expect(signals[0].aborted).toBe(true);
      expect(signals[1].aborted).toBe(false);
      expect(text('workspace')).toBe('loading');
    });

    it('ignores a load that resolves after sign-in', async () => {
      let resolveLoad: (value: Principal) => void = () => undefined;
      vi.mocked(authAPI.me).mockReturnValue(
        new Promise<Principal>((resolve) => {
          resolveLoad = resolve;
        })
      );
      const user = userEvent.setup();
      await renderProvider();

      await user.click(screen.getByRole('button', { name: 'Sign in' }));
      await waitFor(() => expect(text('name')).toBe('Administrator'));
      resolveLoad(scientist());
      await flush();

      expect(text('name')).toBe('Administrator');
      expect(apiClient.getActiveWorkspace()).toBe(sandboxId);
    });

    it('keeps the session when the navigation timer has nothing pending', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      vi.mocked(authAPI.me).mockResolvedValue(admin());
      await renderProvider();
      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));

      await act(async () => {
        await vi.advanceTimersByTimeAsync(6000);
      });

      expect(text('workspace')).toBe('Sandbox');
      expect(text('error')).toBe('no error');
    });
  });
});
