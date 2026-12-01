import { describe, expect, it } from 'vitest';
import { devPersonaKeyForPrincipal, isDevPersonaSelectionEnabled } from '@/lib/dev-auth';

describe('development persona selection', () => {
  it('requires both development gates', () => {
    const enabled = { buildMode: 'development', authMode: 'disabled' } as const;

    expect(isDevPersonaSelectionEnabled(enabled)).toBe(true);
    expect(isDevPersonaSelectionEnabled({ ...enabled, buildMode: 'production' })).toBe(false);
    expect(isDevPersonaSelectionEnabled({ ...enabled, authMode: 'api_key' })).toBe(false);
  });

  it('maps only seeded principal IDs to selector keys', () => {
    expect(devPersonaKeyForPrincipal('00000000-0000-0000-0000-000000000201')).toBe(
      'company-scientist'
    );
    expect(devPersonaKeyForPrincipal('00000000-0000-0000-0000-000000000999')).toBeNull();
  });
});
