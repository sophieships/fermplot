import type { Metadata } from 'next';
import { Suspense } from 'react';
import { AcceptInviteForm } from '@/features/auth/components/accept-invite-form';

export const metadata: Metadata = {
  title: 'Accept invite · fermPlot',
};

export default function AcceptInvitePage() {
  // useSearchParams inside the form needs a Suspense boundary for static rendering.
  return (
    <Suspense fallback={null}>
      <AcceptInviteForm />
    </Suspense>
  );
}
