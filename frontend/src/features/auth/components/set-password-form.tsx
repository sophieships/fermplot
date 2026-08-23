'use client';

import { useRouter, useSearchParams } from 'next/navigation';
import { type FormEvent, type ReactNode, useEffect, useState } from 'react';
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
import { isAPIError } from '@/lib/api/errors';
import { MIN_PASSWORD_LENGTH, type Principal } from '@/lib/validation/auth.schema';
import { useCurrentUser } from '@/providers/auth-provider';

/** Who a token is for — the same shape for an invite and a password reset. */
export interface TokenPreview {
  email: string;
  display_name: string;
}

/** The strings that differ between "set your first password" and "replace it". */
export interface SetPasswordCopy {
  checkingTitle: string;
  invalidTitle: string;
  invalidMessage: string;
  readyTitle: (displayName: string) => string;
  description: string;
  submitLabel: string;
  submittingLabel: string;
}

export interface SetPasswordFormProps {
  /** Resolve the token to the account it names; reject with a 400 APIError when it is dead. */
  preview: (token: string) => Promise<TokenPreview>;
  /** Exchange the token and the chosen password for a session. */
  submit: (input: { token: string; password: string }) => Promise<Principal>;
  copy: SetPasswordCopy;
  /** Buttons shown under the invalid-token message (e.g. request access, back to sign in). */
  invalidActions: ReactNode;
  /** Prefix for the input ids, so two cards on one test page never collide. */
  idPrefix: string;
}

type TokenState =
  | { kind: 'checking' }
  | { kind: 'invalid' }
  | { kind: 'unavailable' }
  | { kind: 'ready'; preview: TokenPreview };

function policyMessage(error: unknown): string | null {
  if (!isAPIError(error) || error.status !== 422) return null;
  const detail = (error.body as { detail?: { code?: string; message?: string } } | undefined)
    ?.detail;
  if (detail?.code === 'password_policy' && detail.message) return detail.message;
  return 'That password does not meet the policy.';
}

/**
 * The token → password → session card shared by invite acceptance and
 * password reset. Reads `?token=` from the URL, previews who it is for,
 * refuses a short or mismatched password before any round trip, and on
 * success seeds the auth provider and lands on /runs. A 400 from either call
 * means the link is dead, not that anything else is wrong, and is shown as
 * such; a 422 carries the server's own policy message.
 */
export function SetPasswordForm({
  preview,
  submit,
  copy,
  invalidActions,
  idPrefix,
}: SetPasswordFormProps): React.ReactElement {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { signIn } = useCurrentUser();
  const token = searchParams.get('token') ?? '';

  const [state, setState] = useState<TokenState>({ kind: 'checking' });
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
    preview(token)
      .then((result) => {
        if (!cancelled) setState({ kind: 'ready', preview: result });
      })
      .catch((previewError: unknown) => {
        if (cancelled) return;
        // 400 is the server's "not a usable link"; anything else is our
        // problem, not the link's, and must not tell the person to start over.
        setState(
          isAPIError(previewError) && previewError.status === 400
            ? { kind: 'invalid' }
            : { kind: 'unavailable' }
        );
      });
    return () => {
      cancelled = true;
    };
  }, [token, preview]);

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
      const principal = await submit({ token, password });
      signIn(principal);
      router.replace('/runs');
    } catch (submitError) {
      if (isAPIError(submitError) && submitError.status === 400) {
        setState({ kind: 'invalid' });
        return;
      }
      setError(policyMessage(submitError) ?? 'Something went wrong. Try again.');
      setSubmitting(false);
    }
  };

  if (state.kind === 'checking') {
    return (
      <Card>
        <CardHeader>
          <CardTitle>{copy.checkingTitle}</CardTitle>
        </CardHeader>
      </Card>
    );
  }
  if (state.kind === 'invalid') {
    return (
      <Card>
        <CardHeader>
          <CardTitle>{copy.invalidTitle}</CardTitle>
          <CardDescription>{copy.invalidMessage}</CardDescription>
        </CardHeader>
        <CardFooter className="flex flex-col gap-3">{invalidActions}</CardFooter>
      </Card>
    );
  }
  if (state.kind === 'unavailable') {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Could not check your link</CardTitle>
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
        <CardTitle>{copy.readyTitle(state.preview.display_name)}</CardTitle>
        <CardDescription>{copy.description}</CardDescription>
      </CardHeader>
      <form onSubmit={handleSubmit} noValidate>
        <CardContent className="flex flex-col gap-4">
          <div className="flex flex-col gap-2">
            <Label htmlFor={`${idPrefix}-email`}>Email</Label>
            <Input
              id={`${idPrefix}-email`}
              type="email"
              name="email"
              autoComplete="username"
              readOnly
              value={state.preview.email}
            />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor={`${idPrefix}-password`}>Password</Label>
            <Input
              id={`${idPrefix}-password`}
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
            <Label htmlFor={`${idPrefix}-confirm`}>Confirm password</Label>
            <Input
              id={`${idPrefix}-confirm`}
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
            {submitting ? copy.submittingLabel : copy.submitLabel}
          </Button>
        </CardFooter>
      </form>
    </Card>
  );
}
