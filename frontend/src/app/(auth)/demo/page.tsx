import type { Metadata } from 'next';
import { DemoEntry } from '@/features/auth/components/demo-entry';

export const metadata: Metadata = {
  title: 'Demo · fermPlot',
};

export default function DemoPage() {
  return <DemoEntry />;
}
