import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from '@/lib/api/client';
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
  text,
} from './auth-provider-harness';

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

describe('AuthProvider identity load', () => {
  beforeEach(() => {
    resetAuthHarness();
  });

  afterEach(cleanUpAuthHarness);

  describe('remembered workspace', () => {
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
  });

  describe('identity load', () => {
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
  });
});
