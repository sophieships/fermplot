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
import { authAPI } from '@/lib/api/endpoints/auth';
import { isAPIError } from '@/lib/api/errors';
import { type InvitePreview, MIN_PASSWORD_LENGTH } from '@/lib/validation/auth.schema';
import { useCurrentUser } from '@/providers/auth-provider';

type InviteState =
  | { kind: 'checking' }
  | { kind: 'invalid' }
  | { kind: 'unavailable' }
  | { kind: 'ready'; preview: InvitePreview };

const INVALID_MESSAGE = 'This invite link is invalid or has already been used.';

function policyMessage(error: unknown): string | null {
  if (!isAPIError(error) || error.status !== 422) return null;
  const detail = (error.body as { detail?: { code?: string; message?: string } } | undefined)
    ?.detail;
  if (detail?.code === 'password_policy' && detail.message) return detail.message;
  return 'That password does not meet the policy.';
}

function InvalidInvite(): React.ReactElement {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Invite not valid</CardTitle>
        <CardDescription>{INVALID_MESSAGE}</CardDescription>
      </CardHeader>
      <CardFooter className="flex flex-col gap-3">
        <Button asChild className="w-full">
          <Link href="/request-access">Request access</Link>
        </Button>
        <Button asChild variant="outline" className="w-full">
          <Link href="/login">Back to sign in</Link>
        </Button>
      </CardFooter>
    </Card>
  );
}

export function AcceptInviteForm(): React.ReactElement {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { signIn } = useCurrentUser();
  const token = searchParams.get('token') ?? '';

  const [state, setState] = useState<InviteState>({ kind: 'checking' });
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!token) {
      setState({ kind: 'invalid' });
      return;
    }
    let cancelled = false;
    authAPI
      .invitePreview(token)
      .then((preview) => {
        if (!cancelled) setState({ kind: 'ready', preview });
      })
      .catch((previewError: unknown) => {
        if (cancelled) return;
        // 400 is the server's "not a usable invite"; anything else is our
        // problem, not the link's, and must not tell the person to re-apply.
        setState(
          isAPIError(previewError) && previewError.status === 400
            ? { kind: 'invalid' }
            : { kind: 'unavailable' }
        );
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    if (password.length < MIN_PASSWORD_LENGTH) {
      setError(`Use at least ${MIN_PASSWORD_LENGTH} characters.`);
      return;
    }
    if (password !== confirm) {
      setError('The two passwords do not match.');
      return;
    }
    setSubmitting(true);
    try {
      const principal = await authAPI.acceptInvite({ token, password });
      signIn(principal);
      router.replace('/runs');
    } catch (acceptError) {
      if (isAPIError(acceptError) && acceptError.status === 400) {
        setState({ kind: 'invalid' });
        return;
      }
      setError(policyMessage(acceptError) ?? 'Something went wrong. Try again.');
      setSubmitting(false);
    }
  };

  if (state.kind === 'checking') {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Checking your invite…</CardTitle>
        </CardHeader>
      </Card>
    );
  }
  if (state.kind === 'invalid') return <InvalidInvite />;
  if (state.kind === 'unavailable') {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Could not check your invite</CardTitle>
          <CardDescription>
            fermPlot is not reachable right now. Try the link again shortly.
          </CardDescription>
        </CardHeader>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Welcome, {state.preview.display_name}</CardTitle>
        <CardDescription>Choose a password to finish setting up your account.</CardDescription>
      </CardHeader>
      <form onSubmit={handleSubmit} noValidate>
        <CardContent className="flex flex-col gap-4">
          <div className="flex flex-col gap-2">
            <Label htmlFor="invite-email">Email</Label>
            <Input
              id="invite-email"
              type="email"
              name="email"
              autoComplete="username"
              readOnly
              value={state.preview.email}
            />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="invite-password">Password</Label>
            <Input
              id="invite-password"
              type="password"
              name="password"
              autoComplete="new-password"
              required
              minLength={MIN_PASSWORD_LENGTH}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              disabled={submitting}
            />
            <p className="text-muted-foreground text-xs">
              At least {MIN_PASSWORD_LENGTH} characters.
            </p>
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="invite-confirm">Confirm password</Label>
            <Input
              id="invite-confirm"
              type="password"
              name="confirm"
              autoComplete="new-password"
              required
              value={confirm}
              onChange={(event) => setConfirm(event.target.value)}
              disabled={submitting}
            />
          </div>
          {error && (
            <p role="alert" className="text-destructive text-sm">
              {error}
            </p>
          )}
        </CardContent>
        <CardFooter className="mt-6">
          <Button type="submit" className="w-full" disabled={submitting}>
            {submitting ? 'Setting password…' : 'Set password and sign in'}
          </Button>
        </CardFooter>
      </form>
    </Card>
  );
}
