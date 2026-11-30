'use client';

import Link from 'next/link';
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
import type { Principal } from '@/lib/api/endpoints/auth';
import { isAPIError } from '@/lib/api/errors';
import { MIN_PASSWORD_LENGTH } from '@/lib/validation/auth.schema';
import { useCurrentUser } from '@/providers/auth-provider';

export interface TokenPreview {
  email: string;
  display_name: string;
}

export interface SetPasswordCopy {
  checkingTitle: string;
  invalidTitle: string;
  invalidMessage: string;
  readyTitle: (displayName: string) => string;
  /** Only when the flow carries a consequence the title cannot state. */
  description?: string;
  submitLabel: string;
  submittingLabel: string;
}

export interface SetPasswordFormProps {
  preview: (token: string) => Promise<TokenPreview>;
  submit: (input: { token: string; password: string }) => Promise<Principal>;
  copy: SetPasswordCopy;
  invalidActions: ReactNode;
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
 * The token → password → session card shared by invite acceptance and password reset.
 * A 400 from either call means the link is dead; a 422 carries the server's policy message.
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
  const [attempt, setAttempt] = useState(0);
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
        // 400 is "not a usable link"; anything else is our problem and must not tell the person to start over.
        setState(
          isAPIError(previewError) && previewError.status === 400
            ? { kind: 'invalid' }
            : { kind: 'unavailable' }
        );
      });
    return () => {
      cancelled = true;
    };
  }, [token, preview, attempt]);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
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
    (async () => {
      const principal = await submit({ token, password });
      signIn(principal);
      router.replace('/runs');
    })().catch((submitError: unknown) => {
      if (isAPIError(submitError) && submitError.status === 400) {
        setState({ kind: 'invalid' });
        return;
      }
      setError(policyMessage(submitError) ?? 'Something went wrong. Try again.');
      setSubmitting(false);
    });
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
  if (state.kind === 'invalid' || state.kind === 'unavailable') {
    const invalid = state.kind === 'invalid';
    return (
      <Card>
        <CardHeader>
          <CardTitle>{invalid ? copy.invalidTitle : 'Could not check your link'}</CardTitle>
          {invalid ? <CardDescription>{copy.invalidMessage}</CardDescription> : null}
        </CardHeader>
        <CardFooter className="flex flex-col gap-3">
          {invalid ? (
            invalidActions
          ) : (
            <>
              <Button
                className="w-full"
                onClick={() => {
                  setState({ kind: 'checking' });
                  setAttempt((count) => count + 1);
                }}
              >
                Try again
              </Button>
              <Button asChild variant="outline" className="w-full">
                <Link href="/login">Back to sign in</Link>
              </Button>
            </>
          )}
        </CardFooter>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>{copy.readyTitle(state.preview.display_name)}</CardTitle>
        {copy.description ? <CardDescription>{copy.description}</CardDescription> : null}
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
