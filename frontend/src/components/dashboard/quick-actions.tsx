'use client';

import { IconChartBar, IconFlask2, IconRoute2, IconUpload } from '@tabler/icons-react';
import Link from 'next/link';

import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

interface QuickAction {
  href: string;
  icon: React.ComponentType<{ className?: string }>;
  label: string;
}

const ACTIONS: QuickAction[] = [
  { href: '/upload', icon: IconUpload, label: 'Upload Data' },
  { href: '/runs', icon: IconRoute2, label: 'New Run' },
  { href: '/analytics', icon: IconChartBar, label: 'Analytics' },
  { href: '/equipment', icon: IconFlask2, label: 'Equipment' },
];

export function QuickActions(): React.ReactElement {
  return (
    <Card className="col-span-full lg:col-span-2">
      <CardHeader>
        <CardTitle>Quick Actions</CardTitle>
        <CardDescription>Common tasks and operations</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
        {ACTIONS.map(({ href, icon: Icon, label }) => (
          <Button key={href} asChild variant="outline" className="h-20 flex-col gap-2">
            <Link href={href}>
              <Icon className="h-6 w-6" />
              {label}
            </Link>
          </Button>
        ))}
      </CardContent>
    </Card>
  );
}
