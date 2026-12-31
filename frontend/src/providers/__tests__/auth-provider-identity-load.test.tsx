import { act, cleanup, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { deferredBody } from '@/__tests__/fetch-stub';
import { withTabStorage } from '@/__tests__/session-storage';
import { NavUser } from '@/components/nav-user';
import { SidebarProvider } from '@/components/ui/sidebar';
import { apiClient } from '@/lib/api/client';
import type { Principal } from '@/lib/api/endpoints/auth';
import {
  admin,
  adminId,
  answerMe,
  askedWorkspaces,
  cleanUpAuthHarness,
  company,
  companyId,
  failure,
  flush,
  meRequests,
  noAnswer,
  rememberWorkspace,
  renderProvider,
  resetAuthHarness,
  sandbox,
  sandboxId,
  scientist,
  text,
  unreachable,
} from './auth-provider-harness';

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

describe('AuthProvider identity load', () => {
  beforeEach(() => {
    resetAuthHarness();
  });

  afterEach(cleanUpAuthHarness);

  describe('remembered workspace', () => {
    it('reopens this tab’s workspace after another tab switches', async () => {
      await withTabStorage(new Map(), async () => {
        answerMe(admin({ active_workspace: sandbox }), admin({ active_workspace: sandbox }));
        await renderProvider();
        await waitFor(() => expect(text('workspace')).toBe('Sandbox'));
        cleanup();
        rememberWorkspace(adminId, companyId);
        await renderProvider();
        await waitFor(() => expect(text('workspace')).toBe('Sandbox'));
        expect(askedWorkspaces()).toEqual([null, sandboxId]);
      });
    });

    it('asks again without a workspace when the answer names another active workspace', async () => {
      rememberWorkspace(adminId, companyId);
      answerMe(
        admin({ active_workspace: sandbox }),
        admin({ active_workspace: null, context_required: true })
      );

      await renderProvider();

      await waitFor(() => expect(text('workspace')).toBe('none'));
      expect(meRequests()).toHaveLength(2);
      expect(askedWorkspaces()[1]).toBe(null);
      expect(localStorage.removeItem).toHaveBeenCalledWith(`fermplot.workspace.${adminId}`);
    });

    it('asks again when the active workspace is missing from the memberships', async () => {
      rememberWorkspace(adminId, companyId);
      answerMe(
        admin({ workspaces: [sandbox], active_workspace: company }),
        admin({ workspaces: [sandbox], active_workspace: sandbox })
      );

      await renderProvider();

      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));
      expect(meRequests()).toHaveLength(2);
    });

    it('forgets a remembered workspace the server refuses with 422', async () => {
      rememberWorkspace(adminId, companyId);
      answerMe(failure(422, 'Unprocessable'), admin());

      await renderProvider();

      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));
      expect(askedWorkspaces()[1]).toBe(null);
      expect(localStorage.removeItem).toHaveBeenCalledWith(`fermplot.workspace.${adminId}`);
    });

    it('reports a server failure while checking the remembered workspace', async () => {
      rememberWorkspace(adminId, companyId);
      vi.spyOn(console, 'error').mockImplementation(() => undefined);
      answerMe(failure(503, 'Service unavailable'), admin());

      await renderProvider();

      await waitFor(() => expect(text('error')).toBe('API Error: 503 Service unavailable'));
      expect(meRequests()).toHaveLength(1);
      expect(text('name')).toBe('anonymous');
    });
  });

  describe('first sign-in workspace', () => {
    it('leaves a single owned workspace unselected when there is no example workspace', async () => {
      answerMe(admin({ workspaces: [sandbox], active_workspace: null, context_required: true }));

      await renderProvider();

      await waitFor(() => expect(text('name')).toBe('Administrator'));
      expect(text('workspace')).toBe('none');
      expect(apiClient.getActiveWorkspace()).toBeNull();
    });

    it('leaves a service principal without a selected workspace', async () => {
      answerMe(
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
      answerMe(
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
      answerMe(failure(503, 'Service unavailable'));

      const { router } = await renderProvider({ url: '/runs' });

      await waitFor(() => expect(text('error')).toBe('API Error: 503 Service unavailable'));
      expect(router.state.location.href).toBe('/runs');
      expect(router.history.length).toBe(1);
    });

    it('logs each failed load with its attempt number', async () => {
      const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
      answerMe(unreachable);
      const user = userEvent.setup();
      await renderProvider();
      await waitFor(() => expect(text('error')).toBe('Network request failed'));
      expect(consoleError).toHaveBeenLastCalledWith(
        expect.any(String),
        expect.objectContaining({ context: expect.objectContaining({ attempt: 1 }) })
      );

      await user.click(screen.getByRole('button', { name: 'Retry' }));

      await waitFor(() => expect(meRequests()).toHaveLength(2));
      await waitFor(() =>
        expect(consoleError).toHaveBeenLastCalledWith(
          expect.any(String),
          expect.objectContaining({ context: expect.objectContaining({ attempt: 2 }) })
        )
      );
    });

    it('cancels a pending load and keeps loading when retried', async () => {
      answerMe(noAnswer);
      const user = userEvent.setup();
      await renderProvider();
      expect(text('workspace')).toBe('loading');

      await user.click(screen.getByRole('button', { name: 'Retry' }));

      await waitFor(() => expect(meRequests()).toHaveLength(2));
      await flush();
      expect(meRequests().map(({ signal }) => signal?.aborted)).toEqual([true, false]);
      expect(text('workspace')).toBe('loading');
    });

    it('ignores a load that resolves after sign-in', async () => {
      const load = deferredBody<Principal>();
      answerMe(load.response);
      const user = userEvent.setup();
      await renderProvider();
      await flush();

      await user.click(screen.getByRole('button', { name: 'Sign in' }));
      expect(meRequests()[0].signal?.aborted).toBe(true);
      await waitFor(() => expect(text('name')).toBe('Administrator'));
      load.resolve(scientist());
      await flush();

      expect(text('name')).toBe('Administrator');
      expect(apiClient.getActiveWorkspace()).toBe(sandboxId);
    });

    it('keeps the session when the navigation timer has nothing pending', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      answerMe(admin());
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
