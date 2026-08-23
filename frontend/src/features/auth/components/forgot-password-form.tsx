'use client';

import Link from 'next/link';
import { type FormEvent, useState } from 'react';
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
import { isAPIError, isValidationError } from '@/lib/api/errors';

// One message for every outcome the server reports as 202: whether or not the
// address holds an account is exactly what this form must not reveal.
export const RECEIVED_MESSAGE =
  'If an account exists for that address, a reset link is on its way. It expires in an hour.';
const TOO_MANY_MESSAGE = 'Too many attempts from this connection. Wait a minute and try again.';
const UNAVAILABLE_MESSAGE = 'Password reset is not available right now. Try again in a moment.';

function messageForError(error: unknown): string {
  if (isValidationError(error)) return 'Enter a valid email address.';
  if (isAPIError(error)) {
    if (error.status === 429) return TOO_MANY_MESSAGE;
    if (error.status === 503) return UNAVAILABLE_MESSAGE;
  }
  return 'Something went wrong. Try again.';
}

/** The forgot-password card: an address in, the same acknowledgement out whatever it was. */
export function ForgotPasswordForm(): React.ReactElement {
  const [email, setEmail] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [received, setReceived] = useState(false);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await authAPI.forgotPassword({ email });
      setReceived(true);
    } catch (requestError) {
      setError(messageForError(requestError));
    } finally {
      setSubmitting(false);
    }
  };

  if (received) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Check your email</CardTitle>
          <CardDescription>{RECEIVED_MESSAGE}</CardDescription>
        </CardHeader>
        <CardFooter>
          <Button asChild variant="outline" className="w-full">
            <Link href="/login">Back to sign in</Link>
          </Button>
        </CardFooter>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Forgot your password?</CardTitle>
        <CardDescription>
          Enter the email for your fermPlot account and we&apos;ll send a link to choose a new one.
        </CardDescription>
      </CardHeader>
      <form onSubmit={handleSubmit} noValidate>
        <CardContent className="flex flex-col gap-4">
          <div className="flex flex-col gap-2">
            <Label htmlFor="forgot-email">Email</Label>
            <Input
              id="forgot-email"
              type="email"
              name="email"
              autoComplete="username"
              required
              maxLength={255}
              value={email}
              onChange={(event) => setEmail(event.target.value)}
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
            {submitting ? 'Sending…' : 'Send reset link'}
          </Button>
          <p className="text-muted-foreground text-center text-sm">
            Remembered it?{' '}
            <Link href="/login" className="underline underline-offset-4">
              Back to sign in
            </Link>
          </p>
        </CardFooter>
      </form>
    </Card>
  );
}
