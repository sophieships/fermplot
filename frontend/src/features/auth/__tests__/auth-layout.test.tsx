import { cleanup, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { setPrivacyNoticeUrl } from '@/lib/auth-mode';
import { AuthLayout } from '../components/auth-layout';

describe('AuthLayout', () => {
  afterEach(() => {
    setPrivacyNoticeUrl(null);
    cleanup();
  });

  it('links the privacy notice that the deployment names', async () => {
    setPrivacyNoticeUrl('https://example.org/privacy');
    await renderAt('/', <AuthLayout>Sign in</AuthLayout>);

    expect(screen.getByRole('link', { name: 'Privacy' })).toHaveAttribute(
      'href',
      'https://example.org/privacy'
    );
  });

  it('shows no privacy link when the deployment names none', async () => {
    await renderAt('/', <AuthLayout>Sign in</AuthLayout>);

    expect(screen.queryByRole('link', { name: 'Privacy' })).toBeNull();
  });
});
