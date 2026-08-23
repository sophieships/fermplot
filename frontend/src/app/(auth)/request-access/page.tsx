import type { Metadata } from 'next';
import { RequestAccessForm } from '@/features/auth/components/request-access-form';

export const metadata: Metadata = {
  title: 'Request access · fermPlot',
};

export default function RequestAccessPage() {
  return <RequestAccessForm />;
}
