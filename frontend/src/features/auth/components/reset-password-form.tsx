import { getRouteApi, Link } from '@tanstack/react-router';
import { Button } from '@/components/ui/button';
import { authAPI } from '@/lib/api/endpoints/auth';
import { type SetPasswordCopy, SetPasswordForm } from './set-password-form';

const resetRoute = getRouteApi('/_auth/reset-password');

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

export function ResetPasswordForm(): React.ReactElement {
  const { token = '' } = resetRoute.useSearch();
  return (
    <SetPasswordForm
      token={token}
      idPrefix="reset"
      preview={previewReset}
      submit={resetPassword}
      copy={COPY}
      invalidActions={
        <>
          <Button asChild className="w-full">
            <Link reloadDocument to="/forgot-password">
              Request a new link
            </Link>
          </Button>
          <Button asChild variant="outline" className="w-full">
            <Link reloadDocument to="/login">
              Back to sign in
            </Link>
          </Button>
        </>
      }
    />
  );
}
