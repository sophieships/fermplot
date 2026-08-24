'use client';

import Link from 'next/link';
import { Button } from '@/components/ui/button';
import { authAPI } from '@/lib/api/endpoints/auth';
import { type SetPasswordCopy, SetPasswordForm } from './set-password-form';

const COPY: SetPasswordCopy = {
  checkingTitle: 'Checking your invite…',
  invalidTitle: 'This invite no longer works',
  invalidMessage:
    'It may have expired, already been used, or belonged to an account removed during the beta. Choose the recovery path that matches your situation.',
  readyTitle: (displayName) => `Welcome, ${displayName}`,
  description: 'Choose a password to finish setting up your account.',
  submitLabel: 'Set password and sign in',
  submittingLabel: 'Setting password…',
};

// Module-level so the preview effect's dependency is stable across renders.
const previewInvite = (token: string) => authAPI.invitePreview(token);
const acceptInvite = (input: { token: string; password: string }) => authAPI.acceptInvite(input);

/** The invite-acceptance card: an invite token in, a first password and a session out. */
export function AcceptInviteForm(): React.ReactElement {
  return (
    <SetPasswordForm
      idPrefix="invite"
      preview={previewInvite}
      submit={acceptInvite}
      copy={COPY}
      invalidActions={
        <>
          <Button asChild className="w-full">
            <Link href="/forgot-password">Email me a new sign-in link</Link>
          </Button>
          <Button asChild variant="outline" className="w-full">
            <Link href="/request-access">Request access again</Link>
          </Button>
          <Button asChild variant="ghost" className="w-full">
            <Link href="/login">Back to sign in</Link>
          </Button>
        </>
      }
    />
  );
}
