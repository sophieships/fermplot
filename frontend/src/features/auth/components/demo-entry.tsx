'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';
import { Card, CardFooter, CardHeader, CardTitle } from '@/components/ui/card';
import { authAPI } from '@/lib/api/endpoints/auth';
import { isAPIError } from '@/lib/api/errors';
import { useCurrentUser } from '@/providers/auth-provider';

export const DEMO_UNAVAILABLE_MESSAGE = 'The demo is not available right now';
const TOO_MANY_MESSAGE = 'Too many attempts from this connection. Wait a minute and try again.';

export function DemoEntry(): React.ReactElement {
  const router = useRouter();
  const { principal, isLoading, signIn } = useCurrentUser();
  const [failure, setFailure] = useState<string | null>(null);
  // One request per visit: development's double-mounted effect would otherwise open two
  // sessions and leave the first one's cookies overwritten.
  const started = useRef(false);

  useEffect(() => {
    if (isLoading || started.current) return;
    started.current = true;
    if (principal) {
      router.replace('/runs');
      return;
    }
    authAPI
      .startDemo()
      .then((demoPrincipal) => {
        signIn(demoPrincipal);
        router.replace('/runs');
      })
      .catch((error: unknown) => {
        if (isAPIError(error) && error.status === 409) {
          router.replace('/runs');
          return;
        }
        setFailure(
          isAPIError(error) && error.status === 429 ? TOO_MANY_MESSAGE : DEMO_UNAVAILABLE_MESSAGE
        );
      });
  }, [isLoading, principal, router, signIn]);

  return (
    <Card>
      <CardHeader>
        <CardTitle role={failure ? 'alert' : 'status'}>
          {failure ?? 'Opening the demo workspace…'}
        </CardTitle>
      </CardHeader>
      {failure && (
        <CardFooter className="flex flex-col gap-3 text-sm">
          <Link href="/login" className="underline underline-offset-4">
            Sign in
          </Link>
          <Link href="/request-access" className="underline underline-offset-4">
            Request access
          </Link>
        </CardFooter>
      )}
    </Card>
  );
}
