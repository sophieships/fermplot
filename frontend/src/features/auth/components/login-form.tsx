import { getRouteApi, Link, useNavigate } from '@tanstack/react-router';
import { type FormEvent, useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { safeNextPath } from '@/lib/api/auth-session';
import { authAPI } from '@/lib/api/endpoints/auth';
import { isAPIError, isValidationError } from '@/lib/api/errors';
import { oidcMode } from '@/lib/auth-mode';
import { logError } from '@/lib/error-utils';
import { toast } from '@/lib/toast';
import { useCurrentUser } from '@/providers/auth-provider';

const loginRoute = getRouteApi('/_auth/login');

// One string for every credential failure: the backend answers 401 identically so sign-in
// cannot enumerate accounts, and distinguishing here would undo that.
const INVALID_CREDENTIALS_MESSAGE = 'Email or password is incorrect.';
const TOO_MANY_ATTEMPTS_MESSAGE = 'Too many sign-in attempts. Wait a minute and try again.';
const UNAVAILABLE_MESSAGE = 'Sign-in is not available right now. Try again in a moment.';

function messageForError(error: unknown): string {
  if (isValidationError(error)) return 'Enter a valid email address.';
  if (isAPIError(error)) {
    if (error.status === 401) return INVALID_CREDENTIALS_MESSAGE;
    if (error.status === 429) return TOO_MANY_ATTEMPTS_MESSAGE;
    if (error.status === 503) return UNAVAILABLE_MESSAGE;
  }
  return 'Something went wrong. Try again.';
}

export function LoginForm(): React.ReactElement {
  const navigate = useNavigate();
  const { signIn, isAuthenticated, principal } = useCurrentUser();
  const search = loginRoute.useSearch();
  const next = safeNextPath(search.next);
  const institution = oidcMode();
  const identity = principal?.oidc_identity;

  useEffect(() => {
    if (!isAuthenticated || (institution && principal?.demo)) return;
    if (institution && search.oidc === 'linked' && identity) {
      toast.success('Institution account linked.', {
        description: `Account ${identity.subject} at ${identity.issuer}`,
      });
    } else if (institution && (search.oidc === 'failed' || search.oidc === 'linked')) {
      toast.error(
        'Could not confirm the link. Check your fermPlot password or contact your administrator.'
      );
    }
    void navigate({ href: next, replace: true });
  }, [institution, isAuthenticated, principal?.demo, identity, next, navigate, search.oidc]);

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [demoAvailable, setDemoAvailable] = useState(false);

  useEffect(() => {
    let current = true;
    authAPI
      .demoAvailability()
      .then(({ available }) => {
        if (current) setDemoAvailable(available);
      })
      // No answer is not an offer: the button stays hidden.
      .catch((error: unknown) =>
        logError(error, { context: 'auth', operation: 'demoAvailability' })
      );
    return () => {
      current = false;
    };
  }, []);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    (async () => {
      const principal = await authAPI.login({ email, password });
      signIn(principal);
      void navigate({ href: next, replace: true });
    })().catch((loginError: unknown) => {
      setError(messageForError(loginError));
      setSubmitting(false);
    });
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>Sign in</CardTitle>
        {search.expired === '1' && (
          <p role="alert" className="text-sm text-destructive">
            Your session ended. Unsaved edits were lost. Sign in and check your last changes before
            retrying.
          </p>
        )}
      </CardHeader>
      {institution && (
        <CardContent>
          <form method="post" action="/api/auth/oidc/start">
            <Button className="w-full" type="submit" disabled={submitting}>
              Sign in with your institution
            </Button>
          </form>
          {search.oidc === 'failed' && (
            <p role="alert" className="text-destructive mt-3 text-sm">
              Institutional sign-in failed. Try again or request access.
              {institution === 'enabled' &&
                ' If you already have an account, sign in with your password and link it from your profile menu.'}
            </p>
          )}
        </CardContent>
      )}
      <form onSubmit={handleSubmit} noValidate>
        <CardContent className="flex flex-col gap-4">
          <div className="flex flex-col gap-2">
            <Label htmlFor="login-email">Email</Label>
            <Input
              id="login-email"
              type="email"
              name="email"
              autoComplete="username"
              required
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              disabled={submitting}
            />
          </div>
          <div className="flex flex-col gap-2">
            <div className="flex items-center justify-between">
              <Label htmlFor="login-password">Password</Label>
              <Link
                to="/forgot-password"
                className="text-muted-foreground text-xs underline underline-offset-4"
              >
                Forgot password?
              </Link>
            </div>
            <Input
              id="login-password"
              type="password"
              name="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              disabled={submitting}
            />
          </div>
          {error && (
            <p role="alert" className="text-destructive text-sm">
              {error}
            </p>
          )}
        </CardContent>
        <CardFooter className="mt-6 flex flex-col gap-3">
          <Button
            type="submit"
            className="w-full"
            variant={institution ? 'outline' : 'default'}
            disabled={submitting}
          >
            {submitting
              ? 'Signing in…'
              : institution === 'admin_password_only'
                ? 'Administrator sign-in'
                : 'Sign in'}
          </Button>
          <p className="text-muted-foreground text-center text-sm">
            No account yet?{' '}
            <Link to="/request-access" className="underline underline-offset-4">
              Request access
            </Link>
          </p>
          {demoAvailable && (
            <Button asChild variant="outline" className="w-full">
              <Link to="/demo">Try the demo</Link>
            </Button>
          )}
        </CardFooter>
      </form>
    </Card>
  );
}
