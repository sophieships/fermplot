import { getRouteApi, Link } from '@tanstack/react-router';
import { Button } from '@/components/ui/button';
import { authAPI } from '@/lib/api/endpoints/auth';
import { type SetPasswordCopy, SetPasswordForm } from './set-password-form';

const inviteRoute = getRouteApi('/_auth/invite/accept');

const COPY: SetPasswordCopy = {
  checkingTitle: 'Checking your invite…',
  invalidTitle: 'This invite no longer works',
  invalidMessage:
    'It may have expired, already been used, or belonged to an account removed during the beta.',
  readyTitle: (displayName) => `Welcome, ${displayName}`,
  submitLabel: 'Set password and sign in',
  submittingLabel: 'Setting password…',
};

// Module-level so the preview effect's dependency is stable across renders.
const previewInvite = (token: string) => authAPI.invitePreview(token);
const acceptInvite = (input: { token: string; password: string }) => authAPI.acceptInvite(input);

export function AcceptInviteForm(): React.ReactElement {
  const { token = '' } = inviteRoute.useSearch();
  return (
    <SetPasswordForm
      token={token}
      idPrefix="invite"
      preview={previewInvite}
      submit={acceptInvite}
      copy={COPY}
      invalidActions={
        <>
          <Button asChild className="w-full">
            <Link reloadDocument to="/forgot-password">
              Email me a new sign-in link
            </Link>
          </Button>
          <Button asChild variant="outline" className="w-full">
            <Link reloadDocument to="/request-access">
              Request access again
            </Link>
          </Button>
          <Button asChild variant="ghost" className="w-full">
            <Link reloadDocument to="/login">
              Back to sign in
            </Link>
          </Button>
        </>
      }
    />
  );
}
