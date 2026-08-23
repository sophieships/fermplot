'use client';

import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { type FormEvent, useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { safeNextPath } from '@/lib/api/auth-session';
import { authAPI } from '@/lib/api/endpoints/auth';
import { isAPIError, isValidationError } from '@/lib/api/errors';
import { useCurrentUser } from '@/providers/auth-provider';

// One string for every credential failure. The backend answers 401 identically
// for a wrong password, an unknown email and a deactivated account so sign-in
// cannot enumerate accounts; distinguishing them here would undo that.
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
  const router = useRouter();
  const searchParams = useSearchParams();
  const { signIn, isAuthenticated } = useCurrentUser();
  const next = safeNextPath(searchParams.get('next'));

  // The provider still resolves identity on /login; a visitor whose session
  // is alive has nothing to type here, so carry them to where they were going.
  useEffect(() => {
    if (isAuthenticated) router.replace(next);
  }, [isAuthenticated, next, router]);

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const principal = await authAPI.login({ email, password });
      signIn(principal);
      router.replace(next);
    } catch (loginError) {
      // Field values are left in place on purpose: a typo in the password
      // should not cost the person their email address as well.
      setError(messageForError(loginError));
      setSubmitting(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>Sign in</CardTitle>
        <CardDescription>Use the email and password for your fermPlot account.</CardDescription>
      </CardHeader>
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
                href="/forgot-password"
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
          <Button type="submit" className="w-full" disabled={submitting}>
            {submitting ? 'Signing in…' : 'Sign in'}
          </Button>
          <p className="text-muted-foreground text-center text-sm">
            No account yet?{' '}
            <Link href="/request-access" className="underline underline-offset-4">
              Request access
            </Link>
          </p>
        </CardFooter>
      </form>
    </Card>
  );
}
