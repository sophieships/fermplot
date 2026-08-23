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

const TOO_MANY_MESSAGE = 'Too many requests from this connection. Wait a minute and try again.';

function messageForError(error: unknown): string {
  if (isValidationError(error)) return 'Check your name and email address.';
  if (isAPIError(error) && error.status === 429) return TOO_MANY_MESSAGE;
  return 'Something went wrong. Try again.';
}

export function RequestAccessForm(): React.ReactElement {
  const [displayName, setDisplayName] = useState('');
  const [email, setEmail] = useState('');
  const [organization, setOrganization] = useState('');
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [received, setReceived] = useState(false);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await authAPI.requestAccess({
        email,
        display_name: displayName,
        organization: organization.trim() ? organization : null,
        reason: reason.trim() ? reason : null,
      });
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
          <CardTitle>Thanks — request received</CardTitle>
          <CardDescription>
            We&apos;ll email you at {email} when you&apos;re approved. The email will carry a link
            to set your password.
          </CardDescription>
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
        <CardTitle>Request access</CardTitle>
        <CardDescription>
          fermPlot is in a closed beta. Tell us who you are and we&apos;ll set up an account.
        </CardDescription>
      </CardHeader>
      <form onSubmit={handleSubmit} noValidate>
        <CardContent className="flex flex-col gap-4">
          <div className="flex flex-col gap-2">
            <Label htmlFor="request-name">Name</Label>
            <Input
              id="request-name"
              name="display_name"
              autoComplete="name"
              required
              maxLength={255}
              value={displayName}
              onChange={(event) => setDisplayName(event.target.value)}
              disabled={submitting}
            />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="request-email">Email</Label>
            <Input
              id="request-email"
              type="email"
              name="email"
              autoComplete="email"
              required
              maxLength={255}
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              disabled={submitting}
            />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="request-organization">
              Organization <span className="text-muted-foreground font-normal">(optional)</span>
            </Label>
            <Input
              id="request-organization"
              name="organization"
              autoComplete="organization"
              maxLength={255}
              value={organization}
              onChange={(event) => setOrganization(event.target.value)}
              disabled={submitting}
            />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="request-reason">
              What do you want to test?{' '}
              <span className="text-muted-foreground font-normal">(optional)</span>
            </Label>
            <textarea
              id="request-reason"
              name="reason"
              rows={3}
              maxLength={2000}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              disabled={submitting}
              className="border-input placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-ring/50 dark:bg-input/30 flex min-h-16 w-full rounded-md border bg-transparent px-3 py-2 text-sm shadow-xs outline-none transition-[color,box-shadow] focus-visible:ring-[3px] disabled:cursor-not-allowed disabled:opacity-50"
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
            {submitting ? 'Sending…' : 'Request access'}
          </Button>
          <p className="text-muted-foreground text-center text-sm">
            Already have an account?{' '}
            <Link href="/login" className="underline underline-offset-4">
              Sign in
            </Link>
          </p>
        </CardFooter>
      </form>
    </Card>
  );
}
