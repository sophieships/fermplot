import type { Principal } from '@/lib/validation/auth.schema';

export function principalFixture(overrides: Partial<Principal> = {}): Principal {
  return {
    id: '00000000-0000-0000-0000-000000000200',
    display_name: 'Ada',
    principal_type: 'user',
    roles: [],
    email: 'ada@example.com',
    platform_roles: [],
    workspaces: [],
    active_workspace: null,
    catalogue_stale: false,
    demo: false,
    example_workspace_id: null,
    context_required: false,
    ...overrides,
  };
}
