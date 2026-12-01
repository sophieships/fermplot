import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { navigation } from '@/__tests__/navigation-mock';
import { authAPI } from '@/lib/api/endpoints/auth';
import { APIError } from '@/lib/api/errors';
import { useCurrentUser } from '../auth-provider';
import {
  admin,
  adminId,
  cleanUpAuthHarness,
  renderProvider,
  resetAuthHarness,
  sandboxId,
  scientist,
  scientistId,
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

vi.mock('@/lib/navigation', () => import('@/__tests__/navigation-mock'));

describe('AuthProvider context values', () => {
  beforeEach(() => {
    resetAuthHarness();
  });

  afterEach(cleanUpAuthHarness);

  describe('context values', () => {
    it('reports the scope, persona and role of a signed-in principal', async () => {
      vi.mocked(authAPI.me).mockResolvedValue(admin());

      renderProvider();

      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));
      expect(text('scope')).toBe(`${adminId}:${sandboxId}`);
      expect(text('persona')).toBe('workspace-administrator');
      expect(text('admin-role')).toBe('admin');
    });

    it('marks the scope as needing a workspace when none is active', async () => {
      vi.mocked(authAPI.me).mockResolvedValue(
        scientist({ active_workspace: null, context_required: true })
      );

      renderProvider();

      await waitFor(() => expect(text('name')).toBe('Scientist'));
      expect(text('scope')).toBe(`${scientistId}:context-required`);
      expect(text('admin-role')).toBe('not admin');
    });

    it('reports the anonymous scope and no persona without a session', async () => {
      navigation.pathname = '/login';
      vi.mocked(authAPI.me).mockRejectedValue(new APIError(401, 'Unauthorized'));

      renderProvider();

      await waitFor(() => expect(text('workspace')).toBe('none'));
      expect(text('scope')).toBe('anonymous');
      expect(text('persona')).toBe('no persona');
      expect(text('admin-role')).toBe('not admin');
    });

    it('warns when a role is read while an identity error is pending', async () => {
      vi.spyOn(console, 'error').mockImplementation(() => undefined);
      const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
      vi.mocked(authAPI.me).mockRejectedValue(new APIError(503, 'Service unavailable'));

      renderProvider();

      await waitFor(() => expect(text('error')).toBe('API Error: 503 Service unavailable'));
      expect(warn).toHaveBeenCalledWith(
        '[Auth] hasRole called while auth error is pending:',
        expect.objectContaining({ status: 503 })
      );
    });

    it('does not warn when reading a role without an error', async () => {
      const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
      vi.mocked(authAPI.me).mockResolvedValue(admin());

      renderProvider();

      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));
      expect(warn).not.toHaveBeenCalled();
    });

    it('does not warn when the pending error is a 401', async () => {
      const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
      vi.mocked(authAPI.me)
        .mockResolvedValueOnce(admin())
        .mockRejectedValueOnce(new APIError(401, 'Unauthorized'));
      const user = userEvent.setup();
      renderProvider();
      await waitFor(() => expect(text('workspace')).toBe('Sandbox'));

      await user.click(screen.getByRole('button', { name: 'Select company' }));

      await waitFor(() => expect(text('error')).toBe('API Error: 401 Unauthorized'));
      expect(warn).not.toHaveBeenCalled();
    });

    it('refuses to read the session outside the provider', () => {
      vi.spyOn(console, 'error').mockImplementation(() => undefined);
      function Orphan(): React.ReactElement {
        useCurrentUser();
        return <p>orphan</p>;
      }

      expect(() => render(<Orphan />)).toThrow('useCurrentUser must be used within AuthProvider');
    });
  });
});
