'use client';

import { IconDatabase } from '@tabler/icons-react';
import { ComingSoon } from '@/components/coming-soon';

export default function DataLibraryView() {
  return (
    <ComingSoon
      title="Data Library"
      description="Browse and manage your bioprocess data library. More features coming soon."
      icon={IconDatabase}
      relatedLink={{
        label: 'Manage Metrics',
        href: '/data-library/metrics',
      }}
    />
  );
}
