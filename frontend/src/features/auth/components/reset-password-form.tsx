'use client';

import Link from 'next/link';
import { Button } from '@/components/ui/button';
import { authAPI } from '@/lib/api/endpoints/auth';
import { type SetPasswordCopy, SetPasswordForm } from './set-password-form';

export const INVALID_RESET_MESSAGE = 'This reset link is invalid, expired, or already used.';

const COPY: SetPasswordCopy = {
  checkingTitle: 'Checking your reset link…',
  invalidTitle: 'Reset link not valid',
  invalidMessage: INVALID_RESET_MESSAGE,
  readyTitle: (displayName) => `Choose a new password, ${displayName}`,
  description: 'Your old password stops working as soon as you set the new one.',
  submitLabel: 'Set new password and sign in',
  submittingLabel: 'Setting password…',
};

// Module-level so the preview effect's dependency is stable across renders.
const previewReset = (token: string) => authAPI.passwordResetPreview(token);
const resetPassword = (input: { token: string; password: string }) => authAPI.resetPassword(input);

/** The reset-password card: a reset token in, a replacement password and a session out. */
export function ResetPasswordForm(): React.ReactElement {
  return (
    <SetPasswordForm
      idPrefix="reset"
      preview={previewReset}
      submit={resetPassword}
      copy={COPY}
      invalidActions={
        <>
          <Button asChild className="w-full">
            <Link href="/forgot-password">Request a new link</Link>
          </Button>
          <Button asChild variant="outline" className="w-full">
            <Link href="/login">Back to sign in</Link>
          </Button>
        </>
      }
    />
  );
}
