import { describe, expect, it } from 'vitest';
import { PrincipalSchema } from '../auth.schema';

const workspace = {
  id: '00000000-0000-0000-0000-000000000100',
  slug: 'development-sandbox',
  name: 'Development Sandbox',
  role: 'scientist',
};

describe('PrincipalSchema', () => {
  it('accepts the complete workspace principal contract', () => {
    const principal = PrincipalSchema.parse({
      id: '00000000-0000-0000-0000-000000000200',
      display_name: 'Developer',
      principal_type: 'user',
      roles: [],
      email: 'developer@fermplot.local',
      platform_roles: [],
      workspaces: [workspace],
      active_workspace: workspace,
      context_required: false,
    });

    expect(principal.active_workspace?.name).toBe('Development Sandbox');
  });

  it('accepts service principals and nullable email', () => {
    const principal = PrincipalSchema.parse({
      id: '00000000-0000-0000-0000-000000000203',
      display_name: 'Ingestion service',
      principal_type: 'service',
      roles: ['custom-platform-role'],
      email: null,
      platform_roles: ['custom-platform-role'],
      workspaces: [],
      active_workspace: null,
      context_required: false,
    });

    expect(principal.email).toBeNull();
  });

  it('rejects an active workspace outside the response shape', () => {
    expect(() =>
      PrincipalSchema.parse({
        id: '00000000-0000-0000-0000-000000000200',
        display_name: 'Developer',
        principal_type: 'user',
        roles: [],
        email: null,
        platform_roles: [],
        workspaces: [workspace],
        active_workspace: { ...workspace, id: 'not-a-uuid' },
        context_required: false,
      })
    ).toThrow();
  });
});
